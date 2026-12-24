"""OpenClaw Skill 87. One foreground writer per client. Supervisor restarts on lease loss."""
import argparse
import fcntl
import json
import os
import sys
import threading
import time
import uuid
from pathlib import Path
from connection import post
from isolation import scope as service_scope, state as account_state

os.umask(0o077)


def state():
    return account_state(os.environ)


def install_one():
    from crm import command, install, upload_media
    from crm.journal import digest, write_json
    from render import render
    from creative import produce
    root = state()
    lease = post("claim", {"contract":"ad-to-text.v1","locationId":os.environ["AD_TO_TEXT_LOCATION_ID"]})
    job = lease.get("job")
    if not job:
        return False
    identity = service_scope(os.environ)
    if job.get("version")!="ad-to-text.v1" or any(job.get(k)!=identity[k] for k in
           ("locationId","companyId","workspaceId","installationId","permissionRevision","tenantId")) or job.get("commandOrigin")!=identity["origin"]:
        raise RuntimeError("Worker contract mismatch")
    job["fence"]=lease["fence"]
    folder = root/digest([job[k] for k in ("companyId","locationId","campaignId","runId")])
    folder.mkdir(mode=0o700,exist_ok=True)
    stopped = threading.Event()
    send_lock = threading.Lock()
    stage = "page"
    def report(**payload):
        with send_lock:
            if stopped.is_set():
                return
            response = post("progress",dict(payload,runId=job["runId"],fence=lease["fence"],eventId=uuid.uuid4().hex))
            if not response.get("ok"):
                raise RuntimeError("Lost lease")
            if payload.get("final"):
                stopped.set()
    def heartbeat():
        while not stopped.wait(30):
            try:
                if state()!=root or (job["command"]=="install" and time.time()*1000>=job["expires"]):
                    raise RuntimeError("Authority expired")
                report()
            except Exception:
                # Never let another remote operation start after failed renewal.
                # Any uncertain write is reconciled from the stored intent.
                os._exit(75)
    def emit(name,status,details=None):
        nonlocal stage
        stage = name
        if (details or {}).get("operation")=="submit":
            if not post("fence",{"runId":job["runId"],"fence":job["fence"]},True).get("ok"):
                raise RuntimeError("Payment lease ended")
        report(stage=name,state=status)
    pulse = threading.Thread(target=heartbeat,daemon=True)
    pulse.start()
    try:
        write_json(folder/"scope.json",{k:job[k] for k in ("companyId","campaignId","revision","planDigest","runId","command")})
        if job["command"]!="install":
            op = job["command"]
            emit("workflow","running")
            bindings = command(job,folder/"crm.json",emit)
            final = {"pause":"Paused","archive":"Archived","restore":"Paused","resume":"Published","rollback":"Paused"}[op]
            report(bindings=bindings,stage="workflow",state="review",final=final)
            return True
        if job.get("adoptionOnly") and (not job["bindings"].get("imported") or job.get("adoptionId")!=job["bindings"].get("transferId")):
            raise RuntimeError("Adoption does not match the reviewed transfer")
        def authorized_upload(meta,path,journal):
            if job.get("adoptionOnly"):
                raise RuntimeError("Adoption does not permit media changes")
            if not post("fence",{"runId":job["runId"],"fence":job["fence"]},True).get("ok"):
                raise RuntimeError("Lease ended")
            return upload_media(meta,path,journal)
        from crm.plan import install_plan
        from crm.provider import managed_client
        from crm import _verify_readiness
        emit("tracking","running")
        if job["answers"].get("style")=="custom" and job["approvals"].get("approvedLayout") is not True:
            raise RuntimeError("The owner must approve the custom page")
        # Check account authority before this worker uploads the approved public photo.
        # No deployment digest is asserted until the final fragment exists.
        scope = install_plan(job,"scope only")
        scope.pop("fragmentDigest")
        _verify_readiness(scope,managed_client(job).preflight(scope))
        emit("page","running")
        if job["bindings"].get("imported"):
            # Import reconciliation compares the exact original bytes.
            fragment = job["bindings"].get("fragment")
        else:
            fragment = render(job,folder,authorized_upload)
        if not fragment:
            raise RuntimeError("Reconcile the missing page fragment before adopting an import")
        report(bindings={"fragment":fragment})
        emit("tracking","running")
        plan = install_plan(job,fragment)
        _verify_readiness(plan,managed_client(job).preflight(plan))
        emit("tracking","review")
        if job["bindings"].get("imported"):
            from crm.captured import run_capture
            client=managed_client(job)
            saved=job["bindings"]
            observed=run_capture(client,"import-reconcile",plan,saved)
            expected=("funnelFolderId","mediaFolderId","workflowFolderId","funnelId","pageId","stepId","agentId","workflowId","url")
            if not observed or any(observed.get(k)!=saved.get(k) for k in expected):
                raise RuntimeError("Imported objects need independent reconciliation")
            if (observed.get("published") is not True or not observed.get("skill44Receipt")
                    or not observed.get("workflowDigest") or observed.get("planDigest")!=job["planDigest"]
                    or observed.get("contentDigest")!=plan["fragmentDigest"] or not observed.get("singleResponder")):
                raise RuntimeError("Imported deployment is not ready")
            from crm import reconcile_import
            bindings=reconcile_import(client,plan,saved,observed)
            for name in ("deployment-prepare","deployment-open"):
                packet={"operation":name,"mode":"mutate","key":digest([name,job["planDigest"]]),
                        "bindings":bindings,"fence":job["fence"],"runId":job["runId"]}
                if not post("deployment",packet,True).get("receipt"):
                    raise RuntimeError("Imported gate incomplete")
            report(stage="review",state="review",bindings=bindings,final="Published")
            return True
        emit("creative","running")
        job["url"]=plan["url"]
        kit = produce(job,folder,emit,authorized_upload)
        if len(kit)!=4:
            raise RuntimeError("Incomplete ad set")
        report(kit=kit,stage="creative",state="review")
        bindings = install(job,fragment,folder/"crm.json",emit)
        bindings.update(approvedPrompt=plan["prompt"],knowledgeVersion=plan["knowledgeVersion"],
                        funnelFolder=plan["folder"],mediaFolder=plan["folder"],workflowFolder=plan["folder"],
                        workflowName=plan["name"],agentName=bindings.get("agentName") or plan["name"],funnelName=plan["name"])
        from notices import bind_page_task
        report(bindings=bindings)
        try:
            bind_page_task(job,bindings)
        except Exception as board_error:
            # A missing board receipt must never cause another provider install.
            write_json(folder/"board-pending.json",{"runId":job["runId"],"kind":type(board_error).__name__})
        report(stage="review",state="review",
               final="Published" if bindings.get("published") else "Built")
        return True
    except Exception as exc:
        next_action = {
            "page":"Reconcile the media upload, central template response and saved page before retry.",
            "tracking":"Check the location profile, line, calendar, guard and current permission revision.",
            "creative":"Check approved art, model, spend reserve and any unreconciled task or upload.",
            "agent":"Read back the scoped agent, prompts and activation status.",
            "workflow":"Check ownership, workflow publication and deployment gates before retry.",
            "review":"Compare provider and local receipts before requesting independent review."
        }.get(stage,"Check the last signed receipt and stop on any ambiguous write.")
        write_json(folder/"interruption.json",{"stage":stage,"kind":type(exc).__name__,
                   "nextAction":next_action,"at":int(time.time())})
        report(stage=stage,state="blocked",final="Needs attention")
        return True
    finally:
        stopped.set()
        pulse.join()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action",choices=["once","serve","launch","opened","certify","reconcile","outcome"])
    action = parser.parse_args().action
    if action in ("once","serve"):
        with (state()/"writer.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            while True:
                if action=="serve":
                    from notices import drain
                    try:
                        drain()
                    except Exception as exc:
                        print("Internal reminder pending. "+type(exc).__name__,file=sys.stderr)
                worked = install_one()
                if action=="once":
                    return
                time.sleep(2 if worked else 20)
    else:
        request = json.load(sys.stdin)
        if action in ("launch","opened"):
            # Trusted OpenClaw dispatch supplies transport metadata separately.
            request = {"eventId":os.environ["OPENCLAW_EVENT_ID"],"chatId":os.environ["OPENCLAW_CHAT_ID"],
                       "private":os.environ["OPENCLAW_CHAT_KIND"]=="direct","campaignId":request.get("campaignId"),
                       "resumeLatest":request.get("resumeLatest") is True}
        print(json.dumps(post("events/outcomes" if action=="outcome" else action,request,
                              signed=action in ("certify","reconcile","outcome"))))


if __name__=="__main__":
    try:
        main()
    except Exception as error:
        print("Skill 87 stopped. Check the private job record. "+type(error).__name__,file=sys.stderr)
        sys.exit(1)
