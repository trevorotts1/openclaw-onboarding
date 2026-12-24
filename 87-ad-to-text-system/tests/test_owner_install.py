"""Deferred owner and edge policy regression cases. No network access."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from isolation import EDGE_FILE, access_record
from owner_binding import verify_owner_line, verify_pilot_line
from owner_routes import check_service_apps, service_destinations
from provision import identity


class OwnerConnection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.profile = dict(
            tenantId="tenant1", installationId="install1", locationId="location1",
            companyId="owner", workspaceId="marketing", permissionRevision="1",
            ownerSubject="person@example.org", ownerChatId="34567", companyName="Pilot",
            locationName="Pilot", commandOrigin="https://cc.example.org",
            domain="page.example.org", publicBase="https://relay.example.org/api/ad-to-text",
            lines=["+12025550100"], calendars=[], pilotOnly=True, pilotContactIds=["controlled"])
        self.env, self.scope = identity(self.profile)

    def test_restart_scope_at_service_and_owner_binding(self):
        from owner_install import service_roster
        plan = dict(tenantId="tenant1", installationId="install1", requestedHost="cc.example.org")
        services = {key:self.profile[key] for key in ("domain","publicBase","calendars","permissionRevision")}
        who = {k:v for k,v in self.profile.items() if k not in {*services,"tenantId","installationId","commandOrigin"}}
        self.assertEqual(service_roster(plan, who, services), self.profile)
        approved = dict(services, pilotEveryMessage=True)
        self.assertEqual(service_roster(plan, who, approved), dict(self.profile, pilotEveryMessage=True))
        self.assertNotIn("pilotEveryMessage", who)
        for change, override in [
            ({"pilotOnly":False},{}), ({"pilotContactIds":["a","b"]},{}),
            ({"pilotContactIds":[]},{}), ({"pilotEveryMessage":False},{}),
            ({},{"pilotEveryMessage":1}), ({},{"permissionRevision":"setup-abc"}),
            ({},{"pilotContactIds":["other"]}), ({},{"locationId":"other"})]:
            with self.subTest(change=change, override=override), self.assertRaises(ValueError):
                service_roster(plan, {**who, **change}, {**approved, **override})

    def save(self, key, record):
        path = self.root/key
        path.write_text(json.dumps(record))
        path.chmod(0o600)
        return str(path)

    def test_offline_owner_evidence_cannot_authorize_binding(self):
        common = dict(locationId="location1", line="+12025550100", requiredSuffix="0100")
        owner = self.save("owner", dict(common, ownerSubject=self.profile["ownerSubject"],
                                       fullNumberConfirmed=True, source="owner"))
        ref = dict(common, enabled=False, ownerConfirmed=True, ownerDirectiveFile=owner,
                   providerConfirmed=False, stagingBlocked=True, requiresRoutingReview=True)
        path = self.save("line-ref", ref)
        verify_owner_line(path, self.profile, "0100")
        with self.assertRaises(ValueError):
            verify_pilot_line(path, self.profile, "0100")
        with self.assertRaises(ValueError):
            verify_owner_line(path, self.profile, "0101")
        evidence = dict(common, kind="verified-inbound-route", inboundSms=True,
                        existingRoute=True, sourceRef="independent")
        ref.update(providerConfirmed=True, requiresRoutingReview=False, stagingBlocked=False,
                   routeVerified=True, providerEvidenceFile=self.save("evidence", evidence))
        verify_pilot_line(self.save("line-ref", ref), self.profile, "0100")
        self.save("evidence", dict(evidence, locationId="other"))
        with self.assertRaises(ValueError):
            verify_pilot_line(path, self.profile, "0100")

    def test_service_credentials_cannot_cross_roles_locations_or_paths(self):
        record = dict(scope=self.scope, role="DISPATCH", tokenId="12345678-1234-1234-1234-123456789012",
                      clientId="fixture1.access", clientSecret="a"*64)
        self.env[EDGE_FILE] = self.save("edge", record)
        self.assertEqual(access_record(self.env,"DISPATCH"), record)
        with self.assertRaises(ValueError):
            access_record(self.env,"WRITER")
        with self.assertRaises(ValueError):
            access_record(dict(self.env, AD_TO_TEXT_LOCATION_ID="elsewhere"), "DISPATCH")
        host = "cc.example.org"
        names = service_destinations(host,"dispatch")
        app = dict(domain=names[0], type="self_hosted", self_hosted_domains=names,
                   destinations=[dict(type="public",uri=name) for name in names],
                   policies=[dict(decision="non_identity",include=[{"service_token":{"token_id":record["tokenId"]}}])])
        self.assertEqual(check_service_apps([app],host,{"dispatch":record}), [app])
        with self.assertRaises(ValueError):
            check_service_apps([dict(app,self_hosted_domains=names+[host])],host,{"dispatch":record})
        with self.assertRaises(ValueError):
            check_service_apps([app],host,{"dispatch":dict(record,tokenId="incorrect")})

    def test_portal_has_a_distinct_operator_only_service_policy(self):
        token = dict(scope=self.scope, role="PORTAL", tokenId="12345678-1234-1234-1234-123456789012",
                     clientId="fixture1.access", clientSecret="a"*64)
        self.env[EDGE_FILE] = self.save("portal",token)
        with self.assertRaises(ValueError):
            access_record(self.env,"PORTAL")
        token = dict(role="PORTAL",tokenId=token["tokenId"])
        host = "cc.example.org"
        portal = host+"/api/ad-to-text/portal"
        app = dict(type="self_hosted",domain=portal,self_hosted_domains=[portal],
                   destinations=[dict(type="public",uri=portal)],
                   policies=[dict(decision="bypass",include=[{"everyone":{}}])])
        with self.assertRaises(ValueError):
            check_service_apps([app],host,{"portal":token})
        app["policies"] = [dict(decision="non_identity",include=[{"service_token":{"token_id":token["tokenId"]}}])]
        self.assertEqual(check_service_apps([app],host,{"portal":token}), [app])

    def test_state_directory_rejects_long_socket_and_unknown_volume_before_writing(self):
        from provision import state_path
        with self.assertRaises(ValueError):
            state_path(self.root,self.scope,str(self.root/("x"*104)))
        self.assertEqual(list(self.root.iterdir()), [])
        self.save("identity.json",dict(self.scope,companyId="other"))
        with self.assertRaises(ValueError):
            state_path(self.root,self.scope,str(self.root/"rx.sock"))

    def test_disabled_token_readback_is_mandatory(self):
        from owner_service_access import verify_credential
        item = dict(scope=self.scope,role="PORTAL",tokenId="12345678-1234-1234-1234-123456789012",
                    clientId="fixture1.access",clientSecret="a"*64)
        receipt = dict(enabled=False,id=item["tokenId"],client_id=item["clientId"])
        verify_credential(item,"PORTAL",self.scope,receipt)
        with self.assertRaises(ValueError):
            verify_credential(item,"PORTAL",self.scope,dict(receipt,enabled=True))
        with self.assertRaises(ValueError):
            verify_credential(item,"PORTAL",self.scope,dict(receipt,id="unrelated"))

    def test_host_stage_is_pilot_only_and_cannot_inherit_shared_audience(self):
        from owner_install import host_settings, setting_text
        plan = dict(tenantId="tenant",installationId="installation",port=4190,
                    requestedHost="pilot.example.org")
        old = dict(issuer="https://example.cloudflareaccess.com",audience="shared")
        db = self.root/"fresh.db"
        with self.assertRaises(ValueError):
            host_settings(plan,self.profile,old,db,"shared")
        _, fields = host_settings(plan,self.profile,old,db,"isolated")
        self.assertEqual(fields["AD_TO_TEXT_ENABLED"],"0")
        self.assertEqual(fields["AD_TO_TEXT_PILOT_ONLY"],"1")
        self.assertEqual(fields["AD_TO_TEXT_STOP_BUILDS"],"1")
        self.assertEqual(fields["HOSTNAME"],"127.0.0.1")
        self.assertNotIn("AD_TO_TEXT_SERVICE_KEYS", fields)
        self.assertNotIn("AD_TO_TEXT_LOCATIONS", fields)
        self.assertEqual(list(json.loads(fields["MC_TENANT_REGISTRY_JSON"])),["pilot.example.org"])
        with self.assertRaises(ValueError):
            setting_text(dict(fields, DATABASE_PATH="bad\nOVERRIDE=1"))

    def test_reservation_requires_exact_visitor_origin_and_pending_installation(self):
        from owner_install import fingerprint, require_reservation
        (self.root/"network").mkdir(mode=0o700)
        (self.root/"disabled-host").mkdir(mode=0o700)
        plan = dict(installationId="pilot1", requestedHost="pilot.example.org")
        receipt = dict(schema="ats.edge-reservation.v1", enabled=False, installationId="pilot1",
                       command=plan["requestedHost"], visits="visits.example.org")
        self.save("network/reservation.json",receipt)
        pending = dict(installationId="pilot1", bound=False, enabled=False,
                       reservationSha256=fingerprint(receipt))
        self.save("disabled-host/receipt.json",pending)
        fields = dict(publicBase="https://visits.example.org/api/ad-to-text")
        require_reservation(self.root,plan,fields)
        with self.assertRaises(ValueError):
            require_reservation(self.root,plan,dict(publicBase="https://other.example.org/api/ad-to-text"))
        self.save("disabled-host/receipt.json",dict(pending,bound=True))
        with self.assertRaises(ValueError):
            require_reservation(self.root,plan,fields)
