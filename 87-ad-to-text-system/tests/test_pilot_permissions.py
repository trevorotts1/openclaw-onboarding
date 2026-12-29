import time
from copy import deepcopy
from unittest import TestCase

from pilot_permissions import FLAGS, REQUIRED, reconcile


class ManagedPermissionsTests(TestCase):
    def setUp(self):
        self.owner = dict(pilotOnly=True, pilotContactIds=["test"], lines=["+12025550100"],
                          companyName="Example",locationName="Example",locationId="loc",
                          companyId="company",workspaceId="work",ownerSubject="owner@example.invalid")
        self.plan = dict(installationId="install",tenantId="tenant",enabled=False)
        self.account = dict(pilotOnly=True,locationName="Example",locationId="loc",providerCompanyId="provider")
        self.loc = dict(name="Example",id="loc",companyId="provider")
        self.user = dict(id="user",companyId="provider",email="owner@example.invalid",
                         permissions=dict(FLAGS),roles=dict(role="admin",locationIds=["loc"]),
                         scopes=sorted(REQUIRED),scopesAssignedToOnly=["contacts.write"])
        self.independent = dict(observedAt=int(time.time()),locationId="loc",providerCompanyId="provider",installationId="install",
                                source="managed account current user",matchedSessionUser=True,locationInRoles=True,
                                permissions=dict(FLAGS),scopes=sorted(REQUIRED))
        self.contact = dict(locationId="loc",contactId="test")
        self.pilot = dict(locationId="loc",id="test")

    def reconcile(self):
        return reconcile(self.owner,self.plan,self.account,self.loc,"user",self.user,
                         self.independent,self.contact,self.pilot)

    def test_observation_lasts_two_hours_and_not_one_second_more(self):
        now=int(time.time())
        def at(age):
            self.independent["observedAt"]=now-age
            return reconcile(self.owner,self.plan,self.account,self.loc,"user",self.user,
                             self.independent,self.contact,self.pilot,now=now)
        at(45*60); at(2*60*60)
        for age in (2*60*60+1,-1):
            with self.subTest(age=age), self.assertRaises(ValueError):
                at(age)

    def test_is_a_stable_version_not_a_write_receipt(self):
        result=self.reconcile()
        self.assertFalse(any(result[k] for k in ("crmWritesVerified","releaseAuthorized","messagingAuthorized")))
        self.assertNotIn("owner@example.invalid",str(result))
        self.assertNotIn("+12025550100",str(result))
        self.user["scopes"].reverse()
        self.assertEqual(result,self.reconcile())
        self.owner["lines"]=["+12025550101"]
        self.assertNotEqual(result["permissionRevision"],self.reconcile()["permissionRevision"])

    def test_denies_wrong_principal_scope_or_missing_evidence(self):
        for record,key,value in [
            (self.owner,"pilotOnly",False),(self.owner,"pilotContactIds",["test","other"]),
            (self.user,"email","other@example.invalid"),(self.user,"id","other"),
            (self.user["roles"],"locationIds",["other"]),(self.loc,"companyId","foreign"),
            (self.user,"scopesAssignedToOnly",["workflows.publish"]),(self.user,"scopes",[]),
            (self.user["permissions"],"workflowsReadOnly",True),
            (self.independent,"observedAt",True),
            (self.independent,"observedAt",int(time.time())-7201),
            (self.independent,"observedAt",int(time.time())+600),
            (self.independent,"observedAt",None),
            (self.independent,"locationInRoles",False),(self.independent,"scopes",[]),
            (self.independent,"matchedSessionUser",False),(self.independent,"installationId","foreign"),
            (self.pilot,"id","other"),(self.contact,"locationId","else")]:
            saved=deepcopy(record[key])
            record[key]=value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.reconcile()
            record[key]=saved
