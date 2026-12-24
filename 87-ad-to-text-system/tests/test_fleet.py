"""Deferred local coverage. No live keys or provider traffic."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from crm.highlevel import HighLevel, InstallationBlocked
from isolation import check_lane
from provision import identity, roster


def fictional_number(index):
    # Keep the pagination and tenant fixtures in the 555-0100 to 555-0199 block.
    assert 0 <= index < 100
    return f"+1202555{100 + index:04d}"


def profile(n):
    return dict(tenantId=f"tenant{n}",installationId=f"install{n}",locationId=f"crm{n}",
                companyId="default",workspaceId="marketing",permissionRevision="1",
                ownerSubject=f"owner{n}",ownerChatId=str(n),companyName=f"Company {n}",
                locationName=f"Location {n}",commandOrigin=f"https://console{n}.example",
                domain=f"page{n}.example",publicBase=f"https://relay{n}.example/api/ad-to-text",
                lines=[fictional_number(n)],calendars=[],pilotOnly=True,pilotContactIds=["controlled"])


class Fleet(unittest.TestCase):
    def test_same_local_names_are_scoped_to_each_install(self):
        self.assertEqual(len(roster([profile(1),profile(2)])),2)
        for key in ("tenantId","locationId","installationId","lines","commandOrigin","domain","publicBase"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                roster([profile(1),dict(profile(2),**{key:profile(1)[key]})])
        with self.assertRaises(ValueError):
            roster([profile(1),dict(profile(2),domain="relay1.example")])

    def test_pilot_is_explicit(self):
        for extra in (dict(pilotOnly=False),dict(pilotContactIds=[]),dict(pilotContactIds=["x","x"])):
            with self.assertRaises(ValueError):
                roster([dict(profile(1),**extra)])

    def test_dispatch_rejects_mixed_keys(self):
        env,target=identity(profile(1))
        env.update(AD_TO_TEXT_DISPATCH_SECRET="a"*64)
        self.assertEqual(check_lane("dispatch",env),target)
        for key in ("MC_API_TOKEN","AD_TO_TEXT_WRITER_SECRET","GOHIGHLEVEL_API_KEY"):
            with self.assertRaises(ValueError):
                check_lane("dispatch",dict(env,**{key:"b"*64}))

    def test_unfiltered_inventory_without_total(self):
        provider=HighLevel.__new__(HighLevel)
        provider.location="demo"
        numbers=[dict(phoneNumber=fictional_number(i),capabilities={"sms":True}) for i in range(21)]
        def page(i,rows):
            return dict(status="success",data=dict(page=i,pageSize=20,accountStatus="active",numbers=rows))
        provider.request=Mock(side_effect=[page(0,numbers[:20]),page(1,numbers[20:])])
        self.assertEqual(provider.active_number(numbers[-1]["phoneNumber"]),numbers[-1])
        for rows in ([numbers[0]]*2,[dict(numbers[0],locationId="other")],
                     [dict(numbers[0],capabilities={"sms":False})],numbers[1:4]):
            provider.request=Mock(return_value=page(0,rows))
            with self.assertRaises(InstallationBlocked):
                provider.active_number(numbers[0]["phoneNumber"])
