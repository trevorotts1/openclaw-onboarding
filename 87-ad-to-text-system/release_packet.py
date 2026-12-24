"""Compile a reviewed local release packet. No network or service changes."""
import argparse
import base64
from hashlib import sha256
import os
from pathlib import Path
import re
import sys
import json
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from provision import read, save, encode, require, CASES
from isolation import private


def fingerprint(data):
    return sha256(data.encode()).hexdigest()


def prepare(directory,record,signer,output):
    server = read(directory/"server.json")
    receipt = read(directory/"staged.json")
    require(receipt["schema"]=="ats.install.v2" and receipt["sha256"]==fingerprint(encode(server)))
    profiles=json.loads(server["AD_TO_TEXT_LOCATIONS"])
    p, = profiles
    pilot=p["pilotOnly"]
    # An operator can prepare the site without granting client or CRM access.
    require(p["permissionRevision"] == receipt["scope"]["permissionRevision"])
    require(not p["permissionRevision"].startswith("setup-"))
    require(receipt["pilot"] is pilot and p["enabled"] is False and server["AD_TO_TEXT_ENABLED"]=="0")
    require(record["scope"]==receipt["scope"] and record["stageSha256"]==receipt["sha256"])
    require(record["channel"]==("pilot" if pilot else "production"))
    require(record["businessName"]==p["companyName"] and record["authorized"] is True)
    for k in ("ccRevision","onboardingRevision"):
        require(re.fullmatch("[0-9a-f]{40}",record[k]))
    refs = ["authorizationRef","backupRef","rollbackRef","ownerBindingRef","providerRef","retentionRef","privateRoutesRef"]
    if not pilot:
        refs += ["pilotRef","qcModel","reviewer","implementer","compatibilityRef","guideReviewRef"]
        require(set(record["cases"])==CASES)
        for case in record["cases"].values():
            require(case["status"]=="passed" and isinstance(case["evidenceRef"],str) and case["evidenceRef"].strip())
        require(record["lowerCostReview"] is True)
    require(all(isinstance(record[k],str) and record[k].strip() for k in refs))
    if not pilot:
        require(record["reviewer"].strip().casefold()!=record["implementer"].strip().casefold())
    manifest_hash = ""
    if not pilot or record.get("guideRoot"):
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
    server.update(AD_TO_TEXT_ENABLED="1",AD_TO_TEXT_RELEASE=payload,
                  AD_TO_TEXT_RELEASE_SIGNATURE=base64.b64encode(key.sign(payload.encode())).decode())
    # The trusted public key and actually installed revisions are provisioned independently.
    # STOP_BUILDS remains set during cutover. Operator must explicitly open intake.
    private(output.parent,True)
    save(output,server)


if __name__=="__main__":
    os.umask(0o077)
    ap=argparse.ArgumentParser()
    for name in ("stage","record","signer","output"):
        ap.add_argument(name,type=Path)
    args=ap.parse_args()
    try:
        prepare(private(args.stage,True),read(args.record),args.signer,args.output)
    except Exception as exc:
        sys.exit("Release packet refused. Review private evidence and signing configuration. "+type(exc).__name__)
