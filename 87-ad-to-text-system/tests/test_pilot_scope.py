"""Deferred operator checks. No live identity, network or provider calls."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pilot_scope import compile_scope, digest, write_pair


class SetupScope(unittest.TestCase):
    def setUp(self):
        self.profile = dict(tenantId="demo",installationId="install",companyId="company",workspaceId="workspace",
                            ownerSubject="owner",ownerChatId="123",companyName="Pilot",locationName="Pilot",
                            locationId="location",lines=["+12025550100"],pilotContactIds=["controlled"],
                            commandOrigin="https://console.example.org",publicBase="https://visits.example.org/api/ad-to-text",
                            domain="page.example.org",calendars=[],pilotOnly=True)
        self.observation = dict(locationId="location",domain="page.example.org",connected=True,
                                evidenceRef="domain inventory",observedAt="2026-01-01T12:00:00+00:00")
        self.evidence = dict(account={"id":"location","enabled":False},contact={"id":"controlled"})

    def prepare(self, *, profile=None, observation=None, decision="owner instruction", evidence=None):
        return compile_scope({**self.profile, **(profile or {})},"https://central.example.org",
                             {**self.observation, **(observation or {})},decision,
                             self.evidence if evidence is None else evidence)

    def test_disabled_scope_and_exact_service_fields(self):
        receipt,services = self.prepare()
        self.assertEqual(receipt["allowed"],["private-setup"])
        self.assertEqual(receipt["crmOperations"],[])
        for key in ("enabled","activationApproved","releaseAuthorized","crmWrites","publishing","sending","booking"):
            self.assertIs(receipt[key],False)
        self.assertTrue(receipt["consentRecheckRequired"])
        self.assertEqual(set(services),{"domain","publicBase","calendars","permissionRevision"})
        self.assertEqual(services["calendars"],[])
        self.assertEqual(services["permissionRevision"],receipt.pop("permissionRevision"))
        self.assertEqual(services["permissionRevision"],"setup-"+digest(receipt))

    def test_frozen_scope_and_refs_change_the_revision(self):
        _,fields = self.prepare()
        self.assertEqual(self.prepare(evidence=dict(reversed(list(self.evidence.items()))))[1],fields)
        for change in [dict(decision="new owner instruction"),dict(evidence={"contact":{"id":"other"}}),
                       dict(observation={"evidenceRef":"new observation"}),
                       dict(profile={"pilotContactIds":["another"]}),dict(profile={"lines":["+12025550101"]}),
                       dict(profile={"installationId":"another-installation"})]:
            self.assertNotEqual(self.prepare(**change)[1]["permissionRevision"],fields["permissionRevision"])

    def test_denies_mismatched_or_unverified_domain_and_expanded_scope(self):
        for change in (dict(connected=False),dict(connected=1),dict(domain="other.example.org"),
                       dict(locationId="unrelated"),dict(evidenceRef=" "),dict(observedAt="2026-01-01"),
                       dict(observedAt="2999-01-01T00:00:00Z")):
            with self.assertRaises(ValueError):
                self.prepare(observation=change)
        for change in (dict(pilotOnly=False), dict(pilotContactIds=["a","b"]), dict(lines=[]),
                       dict(calendars=[{"id":"unapproved"}]), dict(permissionRevision="live"),
                       dict(publicBase="https://central.example.org/api/ad-to-text")):
            with self.assertRaises(ValueError):
                self.prepare(profile=change)
        with self.assertRaises(ValueError):
            self.prepare(decision="")

    def test_identical_reentry_preserves_evidence_and_refuses_orphan(self):
        with tempfile.TemporaryDirectory() as parent:
            folder = Path(parent).resolve()
            receipt,services = self.prepare()
            orphan = folder/"pilot-services.json"
            orphan.write_text(json.dumps(services))
            orphan.chmod(0o600)
            with self.assertRaises(ValueError):
                write_pair(folder,receipt,services)
            self.assertFalse((folder/"pilot-scope.json").exists())
            new = folder/"fresh"
            new.mkdir(mode=0o700)
            first = new/"pilot-scope.json"
            first.write_text(json.dumps(receipt))
            first.chmod(0o600)
            write_pair(new,receipt,services)
            second = new/"pilot-services.json"
            second.chmod(0o600)
            before = [item.read_bytes() for item in (first,second)]
            write_pair(new,receipt,services)
            with self.assertRaises(ValueError):
                write_pair(new,*self.prepare(decision="replacement"))
            self.assertEqual(before,[item.read_bytes() for item in (first,second)])
