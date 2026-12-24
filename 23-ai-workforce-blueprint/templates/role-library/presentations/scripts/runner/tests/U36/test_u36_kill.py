"""U36-AT4: the kill test.

The Mac leg runs on this Mac. The plain Linux leg and the Docker leg use the same code on
operator-owned test hosts (open decision B4). Until Trevor names those hosts they are skipped
here and listed NOT DONE under OWNER_TESTS.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import kill_harness as H  # noqa: E402  (puts the scripts folder on the path first)
import fake_lane  # noqa: E402
from runner.ladder import silence_limit  # noqa: E402

LEG = H.host_leg()


def check_leg(tmp_path, leg):
    report = H.run_kill_scenario(tmp_path, leg)
    assert report["leg"] == leg
    assert report["kills"] == 20
    assert report["max_restart_seconds"] <= 60.0
    assert report["done_twice"] == 0
    assert report["units"] == H.PLAN["copies"] + H.PLAN["pictures"]
    assert report["silent_lost"] == 1 and report["silent_done"] == 1
    assert report["restarts"] == 20
    assert report["fake_picture_starts"] == H.PLAN["pictures"]
    return report


@pytest.mark.skipif(LEG != "mac", reason=f"this host is {LEG}; the Mac leg runs only on the operator Mac")
def test_at4_mac_leg_20_hard_kills(tmp_path):
    """20 random hard kills in one run on a Mac: restart within 60 s, done, once only, lost then done."""
    check_leg(tmp_path, "mac")


@pytest.mark.skipif(
    LEG != "linux",
    reason="OWNER_TESTS: the plain Linux leg waits for an operator-owned test host (open decision B4); NOT DONE",
)
def test_at4_linux_leg_20_hard_kills(tmp_path):
    """20 random hard kills in one run on plain Linux (operator-owned test host)."""
    check_leg(tmp_path, "linux")


@pytest.mark.skipif(
    LEG != "docker",
    reason="OWNER_TESTS: the Docker leg waits for an operator-owned test host (open decision B4); NOT DONE",
)
def test_at4_docker_leg_20_hard_kills(tmp_path):
    """20 random hard kills in one run inside Docker (operator-owned test host)."""
    check_leg(tmp_path, "docker")


def test_all_three_host_legs_are_known():
    assert H.leg_from("darwin") == "mac"
    assert H.leg_from("linux") == "linux"
    assert H.leg_from("linux", dockerenv=True) == "docker"
    assert H.leg_from("linux", containerenv=True) == "docker"


def test_plan_timings_make_the_silent_unit_pass_its_limit():
    limit_real_seconds = silence_limit("bulk") / H.PLAN["clock_scale"]
    assert H.PLAN["silent_sleep_s"] > limit_real_seconds + 1.0


def test_fake_lane_is_the_same_every_time_and_gated_on_the_silent_unit(tmp_path):
    plan = {"copies": 3, "pictures": 2, "kie_dir": "fake-kie"}
    plan_dir = tmp_path / "plan"
    plan_dir.mkdir()
    (plan_dir / "outline.json").write_text(
        '{"copies": 3, "pictures": 2, "kie_dir": "fake-kie"}', encoding="utf-8")
    first = fake_lane.units(tmp_path, ["deck"])
    second = fake_lane.units(tmp_path, ["deck"])
    assert [(u.name, u.makes, u.kind, u.needs) for u in first] == \
           [(u.name, u.makes, u.kind, u.needs) for u in second]
    assert {u.name for u in first} == {
        "copy/slide-001", "copy/slide-002", "copy/slide-003", "picture/slide-001", "picture/slide-002"}
    silent = [u for u in first if u.name == fake_lane.SILENT_UNIT][0]
    assert silent.needs == ()
    assert all(u.needs == (fake_lane.SILENT_UNIT,) for u in first if u.name != fake_lane.SILENT_UNIT)
    assert fake_lane.units(tmp_path, ["speech"]) == []


def test_fake_picture_service_keeps_calls_and_finds_a_tag(tmp_path):
    kie = fake_lane.FakeKie(tmp_path / "kie")
    task_id = kie.start("picture/slide-001", "tag-one")
    assert kie.find("tag-one") == task_id
    assert kie.find("tag-missing") is None
    assert kie.look(task_id, 0.01) is None
    import time
    time.sleep(0.03)
    assert kie.look(task_id, 0.01) is not None
