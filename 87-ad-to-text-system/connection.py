"""Private Command Center client. Never follows a cross-origin redirect."""
import hashlib
import hmac
import json
import os
import time
import urllib.request
from isolation import scope, ACTIONS, access_record
import uuid


# Cloudflare's edge answers the stock Python-urllib UA with error 1010.
USER_AGENT = "openclaw-onboarding/87-ad-to-text-system connection"


class RefuseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def post(action, data, signed=False, *, timeout=25):
    # signed is retained for existing Skill 6 callers. Every request is signed.
    if action=="sync":
        action="history/sync"
    if action in ("events/inbound","events/outcomes") and data.get("historical") is True:
        action=action.replace("events/","history/")
    role = next((k for k,v in ACTIONS.items() if action in v),None)
    if not role or not isinstance(data,dict):
        raise ValueError("Unsupported service operation")
    account = scope(os.environ)
    for k in ("locationId","companyId","workspaceId","installationId","permissionRevision","tenantId"):
        if k in data and data[k]!=account[k]:
            raise ValueError("Service envelope scope mismatch")
    key = os.environ["AD_TO_TEXT_"+role+"_SECRET"].encode()
    stamp = str(int(time.time()))
    obj = {**data,"requestNonce":uuid.uuid4().hex,"serviceScope":account}
    payload = json.dumps(obj,separators=(",",":"),allow_nan=False,ensure_ascii=False).encode()
    if len(payload)>2097152:
        raise ValueError("Service request too large")
    msg = b"\n".join((b"ats.v2",action.encode(),stamp.encode(),payload))
    headers = {"Content-Type":"application/json","x-ats-time":stamp,
               "x-ats-signature":hmac.new(key,msg,hashlib.sha256).hexdigest(),
               "User-Agent":USER_AGENT}
    req = urllib.request.Request(account["origin"]+"/api/ad-to-text/"+action,data=payload,headers=headers)
    edge = access_record(os.environ, role)
    if edge:
        # HTTPS to the registered owner origin only. Never send the edge secret
        # to a browser, a provider endpoint, redirect target or another tenant.
        req.add_unredirected_header("CF-Access-Client-Id", edge["clientId"])
        req.add_unredirected_header("CF-Access-Client-Secret", edge["clientSecret"])
    with urllib.request.build_opener(urllib.request.ProxyHandler({}),RefuseRedirect()).open(req,timeout=timeout) as response:
        if response.headers.get_content_type()!="application/json":
            raise RuntimeError("Unexpected service response")
        return json.loads(response.read(24*1024*1024))
