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


# Why a run stopped, as fixed codes Command Center turns into "what to click". Matched on the words of our
# own refusals; only the code leaves this box, never the words.
STOP_CODES = (
    ("page-approval-needed", "has not approved this exact draft page"),
    ("automation-publish-needed", "scoped capture for workflow-published"),
    ("automation-publish-needed", "workflow-published: earlier write still needs reconciliation"),
    ("page-publish-needed", "version of your landing page is not published yet"),
    ("page-publish-needed", "approved text button and code yet"),
    ("guard-key-needed", "could not be confirmed to hold the approved saved credential"),
    ("older-draft-edit-needed", "press Edit campaign, submit again"),
    ("creative-pictures-needed", "Supply four pre-approved assets"),
    ("creative-pictures-needed", "image adapter is in shadow mode"),
)


def stop_code(exc, job):
    from crm.journal import InstallationBlocked
    from creative import CreativeBlocked
    if not isinstance(exc, (InstallationBlocked, CreativeBlocked)):
        return None
    # Operator-approved pictures: Edit campaign would change the plan and void that approval.
    if (isinstance(exc, CreativeBlocked) and os.environ.get("AD_TO_TEXT_CREATIVE_APPROVALS")
            and not job.get("capCents") and not (job.get("approvals") or {}).get("suppliedArt")):
        return "creative-approval-needed"
    return next((code for code, words in STOP_CODES if words in str(exc)), None)


def _verify_installation_binding():
    from crm import plan as plan_mod
    verify = getattr(plan_mod, "verify_installation_responder_binding", None)
    if callable(verify):
        return verify()
    return None


def _external_requested(plan_mod, job):
    check = getattr(plan_mod, "external_requested", None)
    if callable(check):
        return bool(check(job))
    if not isinstance(job, dict):
        return False
    if "conversationResponder" in job or "responderDigest" in job:
        return True
    bindings = job.get("bindings")
    return isinstance(bindings, dict) and (
        "conversationResponder" in bindings
        or ("responderDigest" in bindings and "agentId" not in bindings))


def _is_external(plan_mod, plan=None, bindings=None):
    check = getattr(plan_mod, "is_external", None)
    if callable(check):
        if plan is not None and bindings is None:
            return bool(check(plan))
        if plan is None:
            return bool(check(bindings=bindings))
        return bool(check(plan, bindings))
    return ((isinstance(plan, dict) and "conversationResponder" in plan)
            or (isinstance(bindings, dict) and "conversationResponder" in bindings))


def _verify_external_job(plan_mod, job, bindings=None):
    verify = getattr(plan_mod, "verify_external_job", None)
    if not callable(verify):
        raise RuntimeError("External responder validation is unavailable")
    return verify(job, bindings=bindings)


def _ensure_external_bindings(plan_mod, bindings, *, plan=None, job=None, record=None):
    if not isinstance(bindings, dict):
        raise RuntimeError("External installation bindings are missing")
    for key in ("agentId", "agentName", "translationReceipt"):
        bindings.pop(key, None)
    responder = digest_value = None
    if isinstance(record, dict):
        from crm.journal import digest
        responder = record.get("conversationResponder")
        digest_value = digest(record)
    if responder is None and isinstance(plan, dict):
        responder = plan.get("conversationResponder")
        digest_value = digest_value if digest_value is not None else plan.get("responderDigest")
    if responder is None and isinstance(job, dict):
        responder = job.get("conversationResponder")
        digest_value = digest_value if digest_value is not None else job.get("responderDigest")
    if responder is not None:
        if bindings.get("conversationResponder") is None:
            bindings["conversationResponder"] = responder
        elif bindings.get("conversationResponder") != responder:
            raise RuntimeError("External responder binding does not match the verified installation")
    if digest_value is not None:
        if bindings.get("responderDigest") is None:
            bindings["responderDigest"] = digest_value
        elif bindings.get("responderDigest") != digest_value:
            raise RuntimeError("External responder digest does not match the verified installation")
    if (not isinstance(bindings.get("conversationResponder"), str)
            or bindings.get("conversationResponder") not in ("openclaw", "crm_sender_pro")
            or not isinstance(bindings.get("responderDigest"), str)
            or not bindings.get("responderDigest")):
        raise RuntimeError("External responder binding is incomplete")
    validate = getattr(plan_mod, "validate_external_bindings", None)
    if callable(validate):
        validate(bindings, plan=plan if _is_external(plan_mod, plan=plan) else None,
                 complete=False)
    return bindings


def install_one():
    from crm import command, install, upload_media
    from crm import plan as plan_mod
    from crm.journal import InstallationBlocked, digest, write_json
    from render import render
    from creative import CreativeBlocked, produce
    _verify_installation_binding()
    root = state()
    # Advertise the installed renderer in the signed claim. Legacy jobs retain
    # their original prompt even when claimed by an upgraded worker.
    lease = post("claim", {
        "contract": "ad-to-text.v1",
        "locationId": os.environ["AD_TO_TEXT_LOCATION_ID"],
        "namePolicyVersion": plan_mod.NAME_POLICY_VERSION,
    })
    job = lease.get("job")
    if not job:
        return False
    identity = service_scope(os.environ)
    if job.get("version")!="ad-to-text.v1" or any(job.get(k)!=identity[k] for k in
           ("locationId","companyId","workspaceId","installationId","permissionRevision","tenantId")) or job.get("commandOrigin")!=identity["origin"]:
        raise RuntimeError("Worker contract mismatch")
    verified_record = None
    if (_external_requested(plan_mod, job)
            or _is_external(plan_mod, bindings=job.get("bindings"))):
        verified_record = _verify_external_job(plan_mod, job, bindings=job.get("bindings"))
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
    def final_report(pause_state, reason=None, **payload):
        # pauseState and reason: the fixed codes Command Center reads (only these, never free text).
        if job.get("botsOff"):
            payload["botsOff"] = job["botsOff"]  # which of job["bots"] a pause read back off
        codes = {k: v for k, v in (("pauseState", pause_state), ("reason", reason)) if v}
        if codes:
            try:
                return report(**payload,**codes)
            except Exception:
                pass  # a Command Center that refuses a field still has to learn how the run ended
        report(**payload)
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
            # command() returns from a pause only after a fresh read of the bot and the automation.
            final_report("off" if op=="pause" else None,
                         bindings=bindings,stage="workflow",state="review",final=final)
            return True
        if job.get("adoptionOnly") and (not job["bindings"].get("imported") or job.get("adoptionId")!=job["bindings"].get("transferId")):
            raise RuntimeError("Adoption does not match the reviewed transfer")
        def authorized_upload(meta,path,journal,*,recover_digest=None):
            if job.get("adoptionOnly"):
                raise RuntimeError("Adoption does not permit media changes")
            if not post("fence",{"runId":job["runId"],"fence":job["fence"]},True).get("ok"):
                raise RuntimeError("Lease ended")
            if recover_digest is not None:
                return upload_media(meta,path,journal,recover_digest=recover_digest)
            return upload_media(meta,path,journal)
        from crm.plan import install_plan
        from crm.provider import managed_client
        from crm import _verify_readiness, _require_native_install_responder
        emit("tracking","running")
        if job["answers"].get("style")=="custom" and job["approvals"].get("approvedLayout") is not True:
            raise RuntimeError("The owner must approve the custom page")
        # Check account authority before this worker uploads the approved public photo.
        # No deployment digest is asserted until the final fragment exists.
        scope = install_plan(job,"scope only")
        scope.pop("fragmentDigest")
        external = _is_external(plan_mod, plan=scope) or "conversationResponder" in job
        if external:
            verified_record = _verify_external_job(plan_mod, job, bindings=job.get("bindings"))
        else:
            _require_native_install_responder(job, scope)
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
            if external:
                expected=("funnelFolderId","mediaFolderId","workflowFolderId","funnelId","pageId","stepId","workflowId","url")
            else:
                expected=("funnelFolderId","mediaFolderId","workflowFolderId","funnelId","pageId","stepId","agentId","workflowId","url")
            if not observed or any(observed.get(k)!=saved.get(k) for k in expected):
                raise RuntimeError("Imported objects need independent reconciliation")
            if (observed.get("published") is not True or not observed.get("skill44Receipt")
                    or not observed.get("workflowDigest") or observed.get("planDigest")!=job["planDigest"]
                    or observed.get("contentDigest")!=plan["fragmentDigest"] or not observed.get("singleResponder")):
                raise RuntimeError("Imported deployment is not ready")
            from crm import reconcile_import
            bindings=reconcile_import(client,plan,saved,observed)
            if external:
                _ensure_external_bindings(plan_mod, bindings, plan=plan, job=job,
                                          record=verified_record)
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
        if external:
            bindings.update(approvedPrompt=plan["prompt"],knowledgeVersion=plan["knowledgeVersion"],
                            funnelFolder=plan["folder"],mediaFolder=plan["folder"],workflowFolder=plan["folder"],
                            workflowName=plan["name"],funnelName=plan["name"])
            _ensure_external_bindings(plan_mod, bindings, plan=plan, job=job,
                                      record=verified_record)
        else:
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
        record = {"stage":stage,"kind":type(exc).__name__,"nextAction":next_action,"at":int(time.time())}
        # Only our own refusals: their words are written here and safe to keep. Other errors can carry values.
        if isinstance(exc,(InstallationBlocked,CreativeBlocked)):
            record["reason"] = str(exc)
        write_json(folder/"interruption.json",record)
        final_report(getattr(exc,"pause_state",None),stop_code(exc,job),
                     stage=stage,state="blocked",final="Needs attention")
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
                    from notices import check_automations, drain
                    try:
                        drain()
                    except Exception as exc:
                        print("Internal reminder pending. "+type(exc).__name__,file=sys.stderr)
                    check_automations()
                worked = install_one()
                if action=="once":
                    return
                time.sleep(2 if worked else 20)
    else:
        if action in ("launch","opened"):
            _verify_installation_binding()
        if action == "outcome":
            from outcome_bridge import handle_request
            from provider_feed import parse, MAX_PAYLOAD
            raw = sys.stdin.buffer.read(MAX_PAYLOAD+1)
            if len(raw)>MAX_PAYLOAD:
                raise ValueError("Oversized outcome request")
            request = parse(raw)
            if "kind" in request and request["kind"] in ("qualified", "assisted", "paid", "refunded"):
                # Old signed qualified/assisted events are review-only. Never
                # trust the assertion or pass its extra keys as a read request.
                result = {"review": True}
            elif "kind" in request:
                if "schema" in request:
                    raise ValueError("Unexpected outcome request")
                result = post("events/outcomes", request, True)
            else:
                result = handle_request(request)
            print(json.dumps(result or {"submitted": False}))
            return
        request = json.load(sys.stdin)
        if action in ("launch","opened"):
            # Trusted OpenClaw dispatch supplies transport metadata separately.
            request = {"eventId":os.environ["OPENCLAW_EVENT_ID"],"chatId":os.environ["OPENCLAW_CHAT_ID"],
                       "private":os.environ["OPENCLAW_CHAT_KIND"]=="direct","campaignId":request.get("campaignId"),
                       "resumeLatest":request.get("resumeLatest") is True}
        print(json.dumps(post(action,request,signed=action in ("certify","reconcile"))))


if __name__=="__main__":
    try:
        main()
    except Exception as error:
        print("Skill 87 stopped. Check the private job record. "+type(error).__name__,file=sys.stderr)
        sys.exit(1)
