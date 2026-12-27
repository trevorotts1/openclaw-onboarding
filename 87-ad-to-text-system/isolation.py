"""One approved business per installation. No inherited API master credentials."""
import json
import os
import re
import stat
from pathlib import Path
from urllib.parse import urlsplit

FIELDS = {"origin":"CC_PUBLIC_URL","tenantId":"AD_TO_TEXT_TENANT_ID",
          "companyId":"AD_TO_TEXT_COMPANY_ID","installationId":"AD_TO_TEXT_INSTALLATION_ID",
          "workspaceId":"AD_TO_TEXT_WORKSPACE_ID","locationId":"AD_TO_TEXT_LOCATION_ID",
          "permissionRevision":"AD_TO_TEXT_CRM_PERMISSION_REVISION"}
ACTIONS = {"PORTAL":("portal",),"WRITER":("render","art","page-task","workflow-approval","notices","fence","deployment","claim","progress"),
           "EVENT":("receiver-status","events/inbound","events/outcomes"),"HISTORY":("history/inbound","history/outcomes","history/sync"),"VISIT":("visits",),
           "DISPATCH":("launch","opened"),"REVIEW":("certify","reconcile"),"LAUNCH":()}
LANES = {"writer":"WRITER","receiver":"EVENT","backfill":"HISTORY","visits":"VISIT",
         "dispatch":"DISPATCH","review":"REVIEW"}


def scope(env):
    obj = {k:env[v] for k,v in FIELDS.items()}
    url = urlsplit(obj["origin"])
    if (not url.hostname or obj["origin"]!="https://"+url.hostname or
            not all(isinstance(v,str) and v.strip()==v and 0<len(v)<=256 for v in obj.values())):
        raise ValueError("A registered HTTPS origin and exact client identity are required")
    return obj


def private(path,directory=False):
    path = Path(path)
    st = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (not path.is_absolute() or path.resolve()!=path or not kind(st.st_mode)
            or st.st_uid!=os.getuid() or st.st_mode&0o077):
        raise ValueError("Use a private absolute path owned by this service")
    return path


def state(env):
    root = private(env["AD_TO_TEXT_CRM_STATE_DIR"],True)
    saved = json.loads(private(root/"identity.json").read_text())
    identity = scope(env)
    # Permission changes invalidate jobs, but never erase prior provider receipts.
    identity.pop("permissionRevision")
    if identity!=saved:
        raise ValueError("Wrong business state volume")
    return root


def ensure_state_directory(directory):
    """Create descendants only. Never recreate a missing installation root."""
    directory = Path(directory)
    configured = os.environ.get("AD_TO_TEXT_CRM_STATE_DIR")
    if not configured or not directory.is_relative_to(configured):
        # Separate operator paths and standalone callers keep their own roots.
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        return
    root = Path(configured)
    if any(key in os.environ for key in FIELDS.values()) or (root / "identity.json").exists():
        state(os.environ)
    else:
        # Standalone callers without an installation must supply an existing private root.
        private(root, True)
    current = root
    for part in directory.relative_to(root).parts:
        if part == "..":
            raise ValueError("Invalid private state path")
        current = current / part
        current.mkdir(mode=0o700, exist_ok=True)
        if current.is_symlink():
            raise ValueError("Invalid private state path")


EDGE_FILE = "AD_TO_TEXT_ACCESS_FILE"


def access_record(env, role):
    """Private per-role Access file, never a dashboard credential or API token."""
    if EDGE_FILE not in env:
        return None
    path = private(env[EDGE_FILE])
    private(path.parent, True)
    if path.stat().st_nlink != 1 or path.stat().st_size > 8192:
        raise ValueError("Invalid service file")
    record = json.loads(path.read_text(encoding="utf-8"))
    if (role not in LANES.values() or set(record) != {"scope","role","tokenId","clientId","clientSecret"}
            or record["scope"] != scope(env) or record["role"] != role
            or not re.fullmatch(r"[a-f0-9-]{36}", record["tokenId"])
            or not re.fullmatch(r"[a-zA-Z0-9_-]{8,128}\.access", record["clientId"])
            or not re.fullmatch(r"(?:[a-fA-F0-9]{64}|cfast_[a-zA-Z0-9]{48})", record["clientSecret"])):
        raise ValueError("Wrong service identity")
    return record


def check_lane(lane,env):
    if not isinstance(env,dict) or any(type(k)!=str or type(v)!=str or "\x00" in k+v for k,v in env.items()):
        raise ValueError("Expected private string settings")
    identity = scope(env)
    key = "AD_TO_TEXT_"+LANES[lane]+"_SECRET"
    forbidden = {"AD_TO_TEXT_"+r+"_SECRET" for r in ACTIONS} - {key}
    forbidden.update({"AD_TO_TEXT_SERVICE_KEYS","AD_TO_TEXT_LOCATIONS","MC_API_TOKEN","WEBHOOK_SECRET","AD_TO_TEXT_LINE_VERIFY_KEY",
                      "LD_PRELOAD","DYLD_INSERT_LIBRARIES","PYTHONPATH","PYTHONHOME","NODE_OPTIONS"})
    if lane!="receiver":
        forbidden.add("AD_TO_TEXT_GUARD_SECRET")
    if lane not in ("receiver","backfill"):
        forbidden.add("AD_TO_TEXT_SOURCE_SECRET")
    if forbidden.intersection(env) or not re.fullmatch("[a-f0-9]{64}",env.get(key,"")):
        raise ValueError("Role key absent or mixed with unrelated credentials")
    edge = access_record(env, LANES[lane])
    if edge and edge["clientSecret"] == env[key]:
        raise ValueError("Service identities must be independent")
    base = set(FIELDS.values())|{key,"SSL_CERT_FILE","TMPDIR",EDGE_FILE}
    if lane=="visits":
        from relay_edge import host, origin_host, port
        if set(env)-base-{"AD_TO_TEXT_PAGE_ORIGINS","AD_TO_TEXT_RELAY_PORT","AD_TO_TEXT_RELAY_HOST"}:
            raise ValueError("Unexpected public relay setting")
        hosts = {host(env.get("AD_TO_TEXT_RELAY_HOST")), origin_host(env.get("AD_TO_TEXT_PAGE_ORIGINS","")),
                 origin_host(identity["origin"])}
        if len(hosts)!=3:
            raise ValueError("A separate visitor host is required")
        port(env.get("AD_TO_TEXT_RELAY_PORT"))
    if lane in ("dispatch","review") and set(env)-base-{"AD_TO_TEXT_PYTHON"}:
        raise ValueError("Unexpected private command setting")
    if lane in ("writer","receiver","backfill"):
        from crm.registered_lines import verify_registration
        state(env)
        verify_registration(env,LANES[lane])
    if lane in ("writer","receiver") and env.get("GOHIGHLEVEL_LOCATION_ID")!=identity["locationId"]:
        raise ValueError("CRM location mismatch")
    return identity
