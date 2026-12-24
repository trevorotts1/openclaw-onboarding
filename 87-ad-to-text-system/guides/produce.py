"""Authorized production only. One pinned, resumable Skill 74 task per invocation."""
import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from decimal import Decimal, ROUND_CEILING
from pathlib import Path

from guide_pipeline import EXPECTED, LIMITS, file_digest, file_in, scripts, read_json
from happywan import MODEL, digest, prepare, text, token
from task_ledger import connect, receipt, reserve

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from creative import _adapter, _adapter_path, _write


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def bound(value):
    number = Decimal(str(value))
    require(number.is_finite() and number > 0, "Missing positive credit ceiling")
    return int(number.to_integral_value(rounding=ROUND_CEILING))


def preflight(adapter, mapping, approval, work):
    seconds = approval["plannedSeconds"]
    units = approval["billableSeconds"]
    require(type(units) is int and units >= seconds,"Missing billable seconds")
    require(mapping["settings"][mapping["durationField"]] == seconds, "Duration is not pinned")
    current = _adapter(adapter, "schema", "--model", MODEL)
    require(current.get("state") in ("success","validated") and current.get("model_id")==MODEL
            and current.get("schema_source") in ("schema:live","schema:cache")
            and digest(current["data"])==mapping["schemaDigest"], "Schema requires new approval")
    check = _adapter(adapter, "validate", "--model", MODEL, "--payload", str(work/"input.json"))
    require(check.get("state") in ("success","validated") and not check.get("fallback_used")
            and check.get("schema_source") in ("schema:live","schema:cache"), "Provider input changed")
    prompt=read_json(work/"input.json")[mapping["promptField"]]
    (work/"direction.txt").write_text(prompt,encoding="utf-8")
    check = _adapter(adapter,"prompt-budget","--model",MODEL,"--check","--prompt-file",str(work/"direction.txt"))
    require(check.get("state") in ("validated","success") and (check["data"]["status"] in ("OK","VERBATIM") or
            (check["data"]["status"]=="PASS" and check["data"]["exit_code"]==0 and
             check["data"]["floor"]<=len(prompt)<=check["data"]["max"])),
            "Review approved camera direction and prompt length")
    quote = _adapter(adapter, "preflight", "--model", MODEL, "--units", str(units))
    data = quote.get("data") or {}
    settings=mapping["settings"]
    tier=settings.get("resolution")
    if tier in ("720P","480P") and data.get("unit")=="per-second":
        # Skill 74 quotes the maximum tier even for a fixed-resolution reference job.
        require(quote.get("model_id")==MODEL and
                (quote.get("state")=="validated" and data.get("ok") is True or
                 quote.get("state")=="fail" and (quote.get("error") or {}).get("code")=="insufficient_credits"),
                "No current HappyWan price or account balance")
        require(settings.get("reference_task_type")=="reference" and settings.get("duration")==units==seconds
                and mapping.get("imageArrayField")=="reference_image_urls"
                and mapping.get("audioArrayField") in (None,"reference_audio_urls")
                and mapping.get("promptField")=="prompt"
                and set(settings)<= {"resolution","duration","reference_task_type","aspect_ratio","audio","output_format"},
                "Only fixed-duration image and audio reference jobs support tier pricing")
        rates=re.findall(r"(\d+(?:\.\d+)?) credits \(\$(\d+\.\d+)\)/s at (\d+P)\b",data.get("pricing_desc") or "")
        expected={"480P":10,"720P":20,"1080P":40}
        require(len(rates)==3 and {r[2] for r in rates}==set(expected)
                and all(Decimal(n)==expected[t]==Decimal(usd)*200 for n,usd,t in rates)
                and data.get("units")==units and bound(data["credits_estimate"])==40*units,
                "Tier pricing changed. Obtain a new quote")
        total=expected[tier]*seconds
        balance=Decimal(str(data["balance"]))
        require(balance.is_finite() and balance>=Decimal("1.30")*total,"Insufficient credit with reserve")
    else:
        require(quote.get("state")=="validated" and data.get("ok") is True
                and data.get("unit") in ("per-job","per-second"), "No current credit estimate")
        total = bound(data["credits_estimate"])
    require(total<=approval["maxCredits"], "Cost above approved maximum")
    return {"units":units, "unit":data["unit"], "estimatedCredits":total,
            "reservedCredits":approval["maxCredits"],"quotedAt":int(time.time())}


def recover(adapter, work, task, key, db, approval, ident, output):
    saved = work/"recovered.json"
    if saved.exists():
        info = read_json(saved)
        require(info["taskId"]==task and info["jobKey"]==key, "Recovery scope changed")
        for extension in ("mp4","jpg"):
            path=file_in(output,ident+"."+extension,LIMITS[extension])
            require(file_digest(path)==info["mediaSha256"][extension], "Archived media changed")
        return info
    done = _adapter(adapter,"wait","--task-id",task,"--timeout","240",timeout=270)
    require(done.get("task_id")==task and done.get("state")=="success"
            and done.get("model_id") in (None,"",MODEL), "Recover the existing provider task")
    charged = done.get("credits_consumed")
    if charged is not None and Decimal(str(charged)) > approval["maxCredits"]:
        db.execute("INSERT OR IGNORE INTO guide_holds VALUES (?)",(key,))
        raise ValueError("Reconcile provider charges before more work")
    db.execute("UPDATE guide_tasks SET status='success' WHERE job_key=? AND task_id=? AND status!='fail'",(key,task))
    video=work/"provider.mp4"
    if not video.exists():
        download=work/"download"
        download.mkdir(mode=0o700,exist_ok=True)
        result=_adapter(adapter,"save","--task-id",task,"--save-dir",str(download),
                        "--allow-host",approval["resultHost"],timeout=200)
        require(result.get("state")=="success" and len(result["saved_paths"])==1,"Missing provider file")
        src=Path(result["saved_paths"][0]).resolve(strict=True)
        require(src.is_relative_to(download) and src.is_file() and 0<src.stat().st_size<=LIMITS["mp4"],
                "Unrecognized provider output")
        src.replace(video)
    with video.open("rb") as stream:
        require(stream.read(12)[4:8]==b"ftyp","Expected MP4")
    poster=work/"poster.jpg"
    subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-y","-protocol_whitelist","file",
                    "-f","mov","-i",str(video),"-frames:v","1","-q:v","2",str(poster)],
                   check=True,timeout=90,capture_output=True)
    info={"taskId":task,"jobKey":key,"clipId":ident,"model":MODEL,"state":"awaiting-review",
          "authorizationRef":approval["authorizationRef"],"scriptSha256":approval["scriptSha256"],
          "creditsConsumed":charged,"mediaSha256":{}}
    for extension,path in (("mp4",video),("jpg",poster)):
        file_in(work,path.name,LIMITS[extension])
        dest=output/(ident+"."+extension)
        fingerprint=file_digest(path)
        if dest.exists():
            require(not dest.is_symlink() and file_digest(dest)==fingerprint,"Keep previous media immutable")
        else:
            stage=output/("."+ident+"."+extension+".part")
            shutil.copyfile(path,stage)
            stage.replace(dest)
        info["mediaSha256"][extension]=fingerprint
    _write(saved,info)
    return info


def run(root, packet, ident, db, *, queue_only=False):
    grant=packet["grant"]
    version=token(grant["version"],"Library version")
    owner=text(grant["authorizationRef"],"Authorization")
    require(grant.get("approved") is True and grant["accountRef"]==os.environ["AD_TO_TEXT_GUIDE_ACCOUNT"]
            and grant["accountRef"] and set(packet["clips"])==set(EXPECTED),"Unbound library")
    row=packet["clips"][ident]
    approval,mapping,source=row["approval"],row["mapping"],row["source"]
    require(approval["authorizationRef"]==owner and approval["presenterRevision"]==grant["presenterRevision"]
            and approval["language"]==grant["language"]=="en" and approval["sourceDigest"]==digest(source)
            and approval["mappingDigest"]==digest(mapping),"Source approval mismatch")
    request,key=prepare(scripts()[ident],approval,mapping,source["imageUrl"],source.get("audioUrl"))
    require(approval["requestDigest"]==digest(request),"Generation input changed")
    work=root/key
    work.mkdir(mode=0o700,exist_ok=True)
    out=root/("media-"+version)
    out.mkdir(mode=0o700,exist_ok=True)
    require(approval["resultHost"] and "." in approval["resultHost"] and "/" not in approval["resultHost"],"Unapproved media host")
    adapter=_adapter_path()
    prior=db.execute("SELECT task_id,status,library,authorization,credits,cap FROM guide_tasks WHERE job_key=?",(key,)).fetchone()
    if prior:
        task,status,library,auth,credits,cap=prior
        require((library,auth,credits,cap)==(version,owner,approval["maxCredits"],grant["capCredits"])
                and task and status!="fail","Reconcile the original intent. No repeat submission")
    else:
        require(not db.execute("SELECT 1 FROM guide_holds").fetchone(),"Provider charges need reconciliation")
        require(time.time()<grant["expiresAt"],"Expired authorization")
        _write(work/"input.json",request["input"])
        _write(work/"request.json",request)
        quote=preflight(adapter,mapping,approval,work)
        _write(work/"quote.json",quote)
        require(time.time()<grant["expiresAt"],"Expired authorization")
        intent=reserve(db,key,version,owner,approval["maxCredits"],grant["capCredits"])
        require(intent["authorizedToSubmit"],"Another process reserved this task")
        submitted=_adapter(adapter,"submit","--mode","active","--request",str(work/"request.json"))
        _write(work/"submission.json",submitted)
        receipt(db,key,submitted)
        require(submitted["state"]!="fail","Provider rejected this job")
        task=submitted["task_id"]
    if queue_only:
        return {"clipId":ident,"state":"submitted"}
    return recover(adapter,work,task,key,db,approval,ident,out)


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clip",choices=EXPECTED)
    parser.add_argument("packet",type=Path)
    args=parser.parse_args()
    root=Path(os.environ["AD_TO_TEXT_GUIDE_STATE"])
    require(root.is_absolute() and root.is_dir() and not root.is_symlink() and not root.stat().st_mode&0o077,
            "Dedicated private state directory required")
    require(os.environ.get("AD_TO_TEXT_GUIDE_ACTIVE")=="1" and os.environ.get("OPENCLAW_DATA_ROOT")
            and file_digest(args.packet)==os.environ.get("AD_TO_TEXT_GUIDE_PACKET_SHA256"),
            "Separate guide production authorization required")
    packet=read_json(args.packet)
    require(file_digest(args.packet)==os.environ["AD_TO_TEXT_GUIDE_PACKET_SHA256"],"Packet changed")
    with (root/"production.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        db=connect(root/"guide-tasks.sqlite")
        try:
            db.execute("CREATE TABLE IF NOT EXISTS guide_holds (job_key TEXT PRIMARY KEY)")
            result=run(root,packet,args.clip,db)
            print(json.dumps({"clip":args.clip,"state":result["state"]}))
        finally:
            db.close()


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        sys.exit("Guide production stopped. Reconcile the private record. "+type(exc).__name__)
