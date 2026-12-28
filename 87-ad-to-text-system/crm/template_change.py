"""A presentation change revises one held workflow. No allocation or publication here."""
from .highlevel import native_id
from .journal import InstallationBlocked, digest
from .provider import approved_form, compile_workflow, workflow_digest
from .plan import identity


def check_inventory(api, doc, workflow, folder):
    name = doc["definition"].get("name")
    rows = api.workflow("POST", "/workflows/search", {"filters": [
        {"field": "folderId", "operator": "eq", "value": folder},
        {"field": "name", "operator": "eq", "value": name}], "limit": 2})
    records = rows.get("workflows")
    if (doc.get("workflowId") != workflow or doc.get("locationId", api.location) != api.location
            or not name or not isinstance(records, list) or rows.get("searchAfter")
            or not len(records) == rows.get("count") == rows.get("total") == 1
            or (records[0].get("id") or records[0].get("workflowId")) != workflow
            or records[0].get("locationId") != api.location or records[0].get("folderId") != folder
            or records[0].get("name") != name):
        raise InstallationBlocked("Reconcile the exact workflow, location and folder before editing")


def verify_held(api, bridge, plan, bindings):
    """Before restoring the old snapshot, observe the paused newer or already-restored graph."""
    workflow = native_id(bindings["workflowId"])
    folder = native_id(bindings["workflowFolderId"])
    if api.location != plan["locationId"] or bridge.location != api.location:
        raise InstallationBlocked("Rollback connection changed")
    if bindings["workflowApi"] == "v3":
        doc = api.workflow_definition(workflow)
        check_inventory(api, doc, workflow, folder)
    elif bindings.get("workflowDriver") == "skill44-draft":
        from .skill44 import Workflow
        doc = Workflow(bridge).observed(workflow)
        if doc.get("id") != workflow or doc.get("workflowFolderId") != folder:
            raise InstallationBlocked("Rollback workflow identity changed")
    else:
        raise InstallationBlocked("Reconcile this workflow before restoring")
    if (doc.get("status") != "draft" or doc.get("statusUnset") or doc.get("warnings") or
            workflow_digest(doc["definition"], bridge) not in (bindings["rollbackHeldDigest"], bindings["workflowDigest"])):
        raise InstallationBlocked("Restore requires a recognized paused workflow")


def revise(api, journal, plan, bindings, bridge, prior):
    from .captured import run_capture
    workflow = native_id(prior["workflowId"])
    folder = native_id(prior["workflowFolderId"])
    rev = prior["templateSourceRevision"]
    route = prior.get("workflowApi")
    if (type(rev) is not int or not 0 < rev < plan["revision"] or
            bridge.scope != identity(plan) or bridge.location != plan["locationId"] or
            api.location != bridge.location or route != bridge.routes.get("workflowApi") or
            prior.get("workflowDriver") != bridge.routes.get("workflowDriver") or
            not prior.get("responderDigest") or any(prior.get(k) != bindings.get(k)
                for k in ("agentId", "conversationResponder", "responderDigest"))):
        raise InstallationBlocked("Template change requires the same installation, responder and workflow")
    before = {"revision": rev, "workflowId": workflow, "workflowDigest": prior["workflowDigest"]}
    values = dict(bindings, workflowId=workflow, workflowFolderId=folder, workflowApi=route)
    if route == "v3":
        graph = compile_workflow(plan, values, bridge.workflow_capture(plan, values), api.workflow_catalog())
        graph.pop("createFolderIfMissing")
        intent = None

        def read():
            doc = api.workflow_definition(workflow)
            check_inventory(api, doc, workflow, folder)
            return dict(doc, definition=approved_form(doc["definition"], bridge))
    elif route == "managed" and prior.get("workflowDriver") == "skill44-draft":
        from .skill44 import Workflow, approval_intent, definition
        from .principal_binding import check_environment
        driver = Workflow(bridge)
        check_environment(driver.principal_binding)
        values["workflowDriver"] = "skill44-draft"
        intent = dict(approval_intent(bridge, plan, values), revisionOf=before)
        draft = intent["draft"]
        if draft["folderId"] != folder:
            raise InstallationBlocked("Template change points at a different workflow folder")
        graph = dict(definition(draft["templates"], draft["trigger"], draft["allowMultiple"]),
                     name=draft["name"], folderId=folder, targetActionId=draft["templates"][0]["id"])

        def read():
            doc = driver.observed(workflow)
            if doc.get("id") != workflow or doc.get("workflowFolderId") != folder:
                raise InstallationBlocked("Template change read back another workflow")
            return doc
    else:
        raise InstallationBlocked("This workflow driver cannot safely revise the existing draft")

    capture = bridge._section("nativeOperations").get("workflow-revise")
    transition = dict(before, workflowFolderId=folder, nextGraph=digest(graph))
    if (not isinstance(capture, dict) or capture.get("transition") != transition
            or not capture.get("approvalRef") or capture.get("scope") != bridge.scope):
        raise InstallationBlocked("A reviewed, scoped edit of the existing workflow is required")
    proof = {"transition": transition, "capture": digest(capture)}
    name = "workflow-revise"

    def observe(_id, _key):
        doc = read()
        if doc.get("status") != "draft" or doc.get("warnings"):
            raise InstallationBlocked("Pause and reconcile this exact workflow before editing it")
        current = doc["definition"]
        if workflow_digest(current, bridge) == prior["workflowDigest"]:
            if current.get("name") != plan["name"].rsplit(" R", 1)[0] + " R" + str(rev):
                raise InstallationBlocked("Prior workflow does not belong to this campaign revision")
            return None
        compared = {k: v for k, v in current.items() if k != "version" and not (route == "v3" and k == "source")}
        if (name not in journal.state["operations"] or workflow_digest(compared, bridge) != workflow_digest(graph)):
            raise InstallationBlocked("Unexpected workflow change. Leave enrollment paused and reconcile")
        bridge.check_workflow_graph(plan, values, current, saved_observed=doc)
        return {"id": workflow, "workflowFolderId": folder, "workflowDigest": workflow_digest(current, bridge)}

    def write(key):
        from contextlib import nullcontext
        if intent:
            from .approval import decision, request_draft
            approved = request_draft(plan, {"intent": intent})
        with driver.locks.WriteLock(bridge.location) if intent else nullcontext():
            if intent:
                check_environment(driver.principal_binding)
                if driver.degrade.is_write_disabled():
                    raise InstallationBlocked("Skill 44 workflow writes are disabled")
                decision(plan, intent, approved)
            if observe(workflow, key) is not None:
                raise InstallationBlocked("Workflow changed while awaiting approval")
            run_capture(bridge, name, plan, values, mutate=True)
        return workflow

    return journal.apply(name, proof, write, observe, ("workflowFolderId","workflowDigest"), workflow)
