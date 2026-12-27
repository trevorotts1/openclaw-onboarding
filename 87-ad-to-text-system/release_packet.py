"""Compile, check or verify a reviewed local release packet. No network or service changes."""
import argparse
import base64
from hashlib import sha256
import os
from pathlib import Path
import re
import sys
import json
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from provision import read, save, encode, require, CASES
from isolation import ACTIONS, FIELDS, private, scope as installation_scope

CHECK_SCHEMA = "ats.release-check.v1"


def require(value, message=None):
    if not value:
        raise ValueError(message or "Incomplete or conflicting installation input")


def fingerprint(data):
    return sha256(data.encode()).hexdigest()


def key_fingerprint(public_key):
    """SHA-256 of the DER SubjectPublicKeyInfo the operator pinned independently."""
    der = public_key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return sha256(der).hexdigest()


def _bound_scope(profile, scope):
    """True only when every provisioned identity field matches its exact scope."""
    if not isinstance(profile, dict) or not isinstance(scope, dict) or set(scope) != set(FIELDS):
        return False
    env = {v: profile.get("commandOrigin" if k == "origin" else k) for k, v in FIELDS.items()}
    if not all(isinstance(v, str) for v in env.values()):
        return False
    return installation_scope(env) == scope



def read_public_key(path):
    key = serialization.load_pem_public_key(private(path).read_bytes())
    require(isinstance(key, Ed25519PublicKey))
    return key


def _validate_responder_choice(profile, record=None):
    """Bind the signed profile's native/OpenClaw choice to its release proof."""
    if not isinstance(profile, dict):
        raise ValueError("Release profile must be a JSON object")
    from crm.responder import RESPONDERS
    responder = profile.get("conversationResponder")
    if "conversationResponder" in profile:
        require(type(responder) is str and responder in RESPONDERS,
                "Release profile names an unsupported conversation responder")
    if "openclawAgentId" in profile:
        agent_pin = profile.get("openclawAgentId")
        require(responder == "openclaw" and isinstance(agent_pin, str)
                and re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", agent_pin),
                "OpenClaw agent pin requires the OpenClaw responder")
    if record is not None:
        require(isinstance(record, dict), "Release record must be a JSON object")
    if responder != "openclaw":
        if record is not None:
            require("skill38Enrollment" not in record,
                    "Only an OpenClaw release may carry a Skill 38 enrollment record")
        return
    if record is None:
        return
    from crm.plan import https
    from crm.journal import InstallationBlocked
    from skill38_installation import ROUTE_KEYS
    enrollment = record.get("skill38Enrollment")
    require(isinstance(enrollment, dict)
            and set(enrollment) == {"schema", "route", "probe", "readbackUrl"}
            and enrollment.get("schema") == "ats.skill38-enrollment.v1",
            "OpenClaw release requires an approved Skill 38 enrollment and readback")
    try:
        url = https(enrollment["readbackUrl"])
    except InstallationBlocked:
        raise ValueError("Use the approved HTTPS readback service") from None
    require(url.path and not url.query and "@" not in url.netloc, "Invalid readback service")
    route = enrollment.get("route")
    require(isinstance(route, dict) and set(route) == ROUTE_KEYS - {"schema", "scope", "locationName", "releaseDigest"},
            "Skill 38 enrollment route is incomplete or malformed")
    require(isinstance(route["campaignId"], str) and bool(route["campaignId"].strip())
            and type(route["revision"]) is int and route["revision"] > 0,
            "Skill 38 enrollment campaign identity is invalid")
    lines = profile.get("lines")
    number = route["receivingNumber"]
    require(isinstance(lines, list)
            and isinstance(number, str)
            and re.fullmatch(r"\+[1-9][0-9]{7,14}", number) is not None
            and number in lines,
            "Skill 38 enrollment receiving line is not in the signed profile")
    require(isinstance(route["hostname"], str)
            and re.fullmatch(
                r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
                route["hostname"]) is not None
            and isinstance(route["hook"], str)
            and re.fullmatch(r"[a-zA-Z0-9_-]+", route["hook"]) is not None
            and route["hook"] not in ("agent", "wake"),
            "Skill 38 enrollment host or hook is invalid")
    agent = route["agentId"]
    require(isinstance(agent, str)
            and re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", agent) is not None
            and profile.get("openclawAgentId", agent) == agent,
            "Skill 38 enrollment agent differs from the signed profile")
    require(isinstance(route["playbookId"], str)
            and re.fullmatch(r"[a-z0-9][a-z0-9-]*", route["playbookId"]) is not None
            and all(isinstance(route[key], str)
                    and re.fullmatch(r"[a-f0-9]{64}", route[key]) is not None
                    for key in ("playbookSha256", "templateSha256"))
            and route["parallelIngress"] is False
            and all(isinstance(route[key], str) and "\x00" not in route[key]
                    and Path(route[key]).is_absolute() and ".." not in Path(route[key]).parts
                    for key in ("masterFilesDir", "openclawConfig"))
            and Path(route["openclawConfig"]).name == "openclaw.json",
            "Skill 38 enrollment playbook or mapping proof is invalid")
    probe = enrollment.get("probe")
    probe_keys = {"contactId", "conversationId", "messageId"}
    require(isinstance(probe, dict) and set(probe) == probe_keys
            and all(isinstance(probe[key], str)
                    and re.fullmatch(r"[a-zA-Z0-9_-]{1,160}", probe[key]) is not None
                    for key in probe_keys),
            "Skill 38 enrollment buyer probe is incomplete or malformed")
    if profile.get("pilotOnly") is True:
        contacts = profile.get("pilotContactIds")
        require(isinstance(contacts, list) and probe["contactId"] in contacts,
                "The Skill 38 probe must use an approved pilot contact")


def validate(directory, record, signer, public_key=None):
    """Check every local release precondition without writing or signing anything."""
    server = read(directory/"server.json")
    receipt = read(directory/"staged.json")
    require(receipt["schema"]=="ats.install.v2" and receipt["sha256"]==fingerprint(encode(server)))
    require(server.get("AD_TO_TEXT_ENABLED")=="0" and server.get("AD_TO_TEXT_STOP_BUILDS")=="1")
    profiles=json.loads(server["AD_TO_TEXT_LOCATIONS"])
    p, = profiles
    _validate_responder_choice(p, record)
    pilot=p["pilotOnly"]
    # The staged service keys are bound by the signed serviceHash. Refuse a
    # malformed or re-scoped key record rather than signing an unknown shape.
    services=json.loads(server["AD_TO_TEXT_SERVICE_KEYS"])
    service, = services
    require(set(service)=={"scope","keys"} and service["scope"]==receipt["scope"]
            and set(service["keys"])==set(ACTIONS)
            and all(isinstance(v,str) and re.fullmatch("[a-f0-9]{64}",v) for v in service["keys"].values()))
    # An operator can prepare the site without granting client or CRM access.
    require(_bound_scope(p, receipt["scope"]),
            "Staged profile does not match the staged installation scope")
    require(not p["permissionRevision"].startswith("setup-"))
    require(receipt["pilot"] is pilot and p["enabled"] is False)
    require(record["scope"]==receipt["scope"] and record["stageSha256"]==receipt["sha256"])
    require(record["channel"]==("pilot" if pilot else "production"))
    require(record["businessName"]==p["companyName"] and record.get("authorized") is True)
    for k in ("ccRevision","onboardingRevision"):
        require(isinstance(record.get(k),str) and re.fullmatch("[0-9a-f]{40}",record[k]))
    refs = ["authorizationRef","backupRef","rollbackRef","ownerBindingRef","providerRef","retentionRef","privateRoutesRef"]
    if not pilot:
        refs += ["pilotRef","qcModel","reviewer","implementer","compatibilityRef","guideReviewRef"]
        require(isinstance(record.get("cases"),dict) and set(record["cases"])==CASES)
        for case in record["cases"].values():
            require(case["status"]=="passed" and isinstance(case["evidenceRef"],str) and case["evidenceRef"].strip())
        require(record.get("lowerCostReview") is True)
    require(all(isinstance(record.get(k),str) and record[k].strip() for k in refs))
    if not pilot:
        require(record["reviewer"].strip().casefold()!=record["implementer"].strip().casefold())
    # Production has no text-only release. A pilot may explicitly defer guides.
    require(pilot or bool(record.get("guideRoot")), "guideRoot is required outside a pilot")
    require(bool(record.get("guideRoot"))==bool(record.get("guideSha256")),
            "guideRoot and guideSha256 must be supplied together")
    manifest_hash = ""
    if record.get("guideRoot"):
        root=private(record["guideRoot"],True)
        manifest=private(root/"manifest.json")
        data=read(manifest)
        require(data["state"]=="approved" and len(data["clips"])==13)
        manifest_hash=sha256(manifest.read_bytes()).hexdigest()
        require(manifest_hash==record["guideSha256"])
        p["guideBase"]="/api/ad-to-text/guides"
    p["enabled"]=True
    server["AD_TO_TEXT_LOCATIONS"]=encode(profiles)
    # Signed scope is implicit in both the entire profile and service key digest.
    require(record["centralOrigin"]==server["AD_TO_TEXT_CENTRAL_ORIGIN"])
    payload=encode({"centralOrigin":record["centralOrigin"],"schema":"ats.release.v1","channel":record["channel"],
                    "profileHash":fingerprint(server["AD_TO_TEXT_LOCATIONS"]),
                    "serviceHash":fingerprint(server["AD_TO_TEXT_SERVICE_KEYS"]),
                    "ccRevision":record["ccRevision"],"onboardingRevision":record["onboardingRevision"],
                    "guideHash":manifest_hash,"recordHash":fingerprint(encode(record))})
    key=serialization.load_pem_private_key(private(signer).read_bytes(),password=None)
    require(isinstance(key,Ed25519PrivateKey))
    if public_key is not None:
        trusted=read_public_key(public_key)
        require(trusted.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
                ==key.public_key().public_bytes(serialization.Encoding.DER,
                        serialization.PublicFormat.SubjectPublicKeyInfo),
                "signing key does not match the independently pinned release public key")
    return {"server":server,"payload":payload,"key":key,"profile":p}


def summarize(validated):
    """A small non-secret summary suitable for an operator or the commission journal."""
    grant=json.loads(validated["payload"])
    return {"schema":CHECK_SCHEMA,"ok":True,"channel":grant["channel"],
            "installationId":validated["profile"]["installationId"],
            "centralOrigin":grant["centralOrigin"],
            "permissionRevision":validated["profile"]["permissionRevision"],
            "ccRevision":grant["ccRevision"],"onboardingRevision":grant["onboardingRevision"],
            "guideHash":grant["guideHash"],"profileHash":grant["profileHash"],
            "serviceHash":grant["serviceHash"],"recordHash":grant["recordHash"],
            "releaseDigest":fingerprint(validated["payload"]),
            "signerPublicKeySha256":key_fingerprint(validated["key"].public_key())}


def inspect_release(directory, record, signer, public_key=None):
    """Return the summary for a would-be release without writing or signing it."""
    return summarize(validate(directory, record, signer, public_key))


def prepare(directory,record,signer,output,public_key=None):
    validated = validate(directory, record, signer, public_key)
    server, payload, key = validated["server"], validated["payload"], validated["key"]
    server.update(AD_TO_TEXT_ENABLED="1",AD_TO_TEXT_RELEASE=payload,
                  AD_TO_TEXT_RELEASE_SIGNATURE=base64.b64encode(key.sign(payload.encode())).decode())
    # The trusted public key and actually installed revisions are provisioned independently.
    # STOP_BUILDS remains set during cutover. Operator must explicitly open intake.
    private(output.parent,True)
    save(output,server)
    return summarize(validated)


def verify(packet_path, public_key_path):
    """Verify a signed packet against the independently pinned public key."""
    packet_path = private(packet_path)
    packet = read(packet_path)
    require(isinstance(packet,dict) and isinstance(packet.get("AD_TO_TEXT_RELEASE"),str)
            and isinstance(packet.get("AD_TO_TEXT_RELEASE_SIGNATURE"),str))
    trusted = read_public_key(public_key_path)
    raw = packet["AD_TO_TEXT_RELEASE"]
    try:
        signature = base64.b64decode(packet["AD_TO_TEXT_RELEASE_SIGNATURE"], validate=True)
        trusted.verify(signature, raw.encode())
    except (ValueError, InvalidSignature):
        raise ValueError("Signed release does not verify") from None
    grant = json.loads(raw)
    profiles = json.loads(packet.get("AD_TO_TEXT_LOCATIONS","null"))
    p, = profiles
    _validate_responder_choice(p)
    services = json.loads(packet.get("AD_TO_TEXT_SERVICE_KEYS","null"))
    require(isinstance(services, list) and len(services) == 1
            and isinstance(services[0], dict)
            and _bound_scope(p, services[0].get("scope")),
            "Release profile does not match the signed service scope")
    require(grant.get("schema")=="ats.release.v1")
    require(grant.get("profileHash")==fingerprint(packet["AD_TO_TEXT_LOCATIONS"])
            and grant.get("serviceHash")==fingerprint(packet["AD_TO_TEXT_SERVICE_KEYS"]))
    require(grant.get("centralOrigin")==packet.get("AD_TO_TEXT_CENTRAL_ORIGIN"))
    require(packet.get("AD_TO_TEXT_ENABLED")=="1" and packet.get("AD_TO_TEXT_STOP_BUILDS")=="1")
    require(p.get("enabled") is True)
    channel = "pilot" if p.get("pilotOnly") else "production"
    require(grant.get("channel")==channel)
    require(bool(grant.get("guideHash"))==bool(p.get("guideBase"))
            and (not grant.get("guideHash") or re.fullmatch("[0-9a-f]{64}",grant.get("guideHash","")))
            and (channel=="pilot" or bool(grant.get("guideHash"))))
    for k in ("ccRevision","onboardingRevision"):
        require(isinstance(grant.get(k),str) and re.fullmatch("[0-9a-f]{40}",grant[k]))
    return {"schema":CHECK_SCHEMA,"ok":True,"verified":True,"channel":channel,
            "installationId":p.get("installationId"),"centralOrigin":grant["centralOrigin"],
            "permissionRevision":p.get("permissionRevision"),
            "ccRevision":grant["ccRevision"],"onboardingRevision":grant["onboardingRevision"],
            "guideHash":grant.get("guideHash",""),"profileHash":grant["profileHash"],
            "serviceHash":grant["serviceHash"],"recordHash":grant["recordHash"],
            "releaseDigest":fingerprint(raw),
            "packetSha256":sha256(packet_path.read_bytes()).hexdigest(),
            "signerPublicKeySha256":key_fingerprint(trusted)}


def main():
    os.umask(0o077)
    ap=argparse.ArgumentParser(description=__doc__)
    for name in ("stage","record","signer","output"):
        ap.add_argument(name,type=Path,nargs="?")
    ap.add_argument("--check",action="store_true",
                    help="validate local release inputs and print a JSON summary; write nothing")
    ap.add_argument("--verify",type=Path,metavar="PACKET",
                    help="verify an already signed packet against --public-key")
    ap.add_argument("--public-key",type=Path,
                    help="independently pinned Ed25519 SPKI PEM public key")
    args=ap.parse_args()
    if args.verify is not None:
        try:
            require(args.public_key is not None and args.stage is None and args.record is None
                    and args.signer is None and args.output is None and not args.check)
            print(json.dumps(verify(args.verify,args.public_key),sort_keys=True,separators=(",",":")))
        except Exception as exc:
            print(json.dumps({"schema":CHECK_SCHEMA,"ok":False,"error":type(exc).__name__},
                             sort_keys=True,separators=(",",":")))
            sys.exit(2)
        return
    if args.check:
        try:
            require(args.stage is not None and args.record is not None and args.signer is not None
                    and args.output is None)
            report=inspect_release(private(args.stage,True),read(args.record),args.signer,args.public_key)
            print(json.dumps(report,sort_keys=True,separators=(",",":")))
        except Exception as exc:
            print(json.dumps({"schema":CHECK_SCHEMA,"ok":False,"error":type(exc).__name__},
                             sort_keys=True,separators=(",",":")))
            sys.exit(2)
        return
    try:
        require(args.stage is not None and args.record is not None and args.signer is not None
                and args.output is not None)
        prepare(private(args.stage,True),read(args.record),args.signer,args.output,args.public_key)
    except Exception as exc:
        sys.exit("Release packet refused. Review private evidence and signing configuration. "+type(exc).__name__)


if __name__=="__main__":
    main()
