import json
import os
import re
from pathlib import Path
from urllib.request import Request, urlopen

import pytest


CONTRACT = str(Path(__file__).resolve().parents[1] / "contracts/usgs_event_gate.py")
ORIGIN = 1796713200000
REVISION = 1796713300000
EVENT = "us99999test"
API = "https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson&includedeleted=true&eventid="
GLOBAL = "[-1800000,-900000,1800000,900000]"
DATELINE = "[1700000,-100000,-1700000,100000]"


@pytest.fixture
def gate(direct_deploy, direct_vm):
    direct_vm.warp("2026-12-08T08:00:00+00:00")
    return direct_deploy(CONTRACT, sdk_version="v0.2.16")


def payload(event=EVENT, status="reviewed", updated=REVISION, mag=6.49, lon=179.4, lat=4.2, kind="earthquake"):
    return {"id": event, "type": "Feature", "properties": {
        "mag": mag, "status": status, "time": ORIGIN, "type": kind,
        "updated": updated, "magType": "MwW", "place": "Display text",
    }, "geometry": {"type": "Point", "coordinates": [lon, lat, 35.0]}}


def response(vm, body, event=EVENT, status=200):
    vm.clear_mocks()
    vm.mock_web("^" + re.escape(API + event) + "$", {
        "method": "GET", "status": status, "body": body if isinstance(body, str) else json.dumps(body),
    })


def decide(gate, sequence, event=EVENT, origin=0, age=3600, stability=60, magnitude=600, bounds=GLOBAL):
    return gate.event_gate(event, sequence, origin, age, stability, magnitude, bounds)


def test_review_and_two_spaced_observations(gate, direct_vm):
    assert decide(gate, 0) == "unobserved"
    response(direct_vm, payload(status="automatic"))
    gate.observe(EVENT, 0)
    assert decide(gate, 1) == "awaiting_review"

    response(direct_vm, payload(updated=REVISION + 1))
    direct_vm.warp("2026-12-08T08:01:00+00:00")
    assert gate.observe(EVENT.upper(), 1) == 2
    direct_vm.warp("2026-12-08T08:02:30+00:00")
    assert decide(gate, 2) == "awaiting_stability"
    gate.observe(EVENT, 2)
    assert decide(gate, 3) == "trigger_eligible"
    assert decide(gate, 3, stability=91) == "awaiting_stability"
    assert gate.get_checkpoint(EVENT)["observed_stability_seconds"] == "90"
    assert decide(gate, 2) == "checkpoint_changed"
    assert decide(gate, 3, origin=ORIGIN + 1) == "event_too_old"
    assert decide(gate, 3, magnitude=650) == "below_threshold"
    direct_vm.warp("2026-12-08T08:04:00+00:00")
    assert decide(gate, 3, age=60) == "stale"


def test_cosmetic_revision_keeps_stability_but_magnitude_change_resets_it(gate, direct_vm):
    response(direct_vm, payload())
    gate.observe(EVENT, 0)
    direct_vm.warp("2026-12-08T08:02:00+00:00")
    newer = payload(updated=REVISION + 1)
    newer["properties"]["place"] = "Renamed"
    newer["geometry"]["coordinates"][2] = 40
    response(direct_vm, newer)
    gate.observe(EVENT, 1)
    assert decide(gate, 2) == "trigger_eligible"
    assert gate.get_checkpoint(EVENT)["source_updated_ms"] == str(REVISION + 1)

    response(direct_vm, payload(updated=REVISION + 2, mag=5.8))
    gate.observe(EVENT, 2)
    assert decide(gate, 3) == "awaiting_stability"
    assert gate.get_checkpoint(EVENT)["observed_stability_seconds"] == "0"


@pytest.mark.parametrize("lon,bounds,decision", [
    (179.4, DATELINE, "trigger_eligible"),
    (-179.4, DATELINE, "trigger_eligible"),
    (160, DATELINE, "outside_region"),
    (180, "[-1800000,-100000,-1700000,100000]", "trigger_eligible"),
])
def test_region_boundary_and_antimeridian(gate, direct_vm, lon, bounds, decision):
    response(direct_vm, payload(lon=lon))
    gate.observe(EVENT, 0)
    direct_vm.warp("2026-12-08T08:01:00+00:00")
    gate.observe(EVENT, 1)
    assert decide(gate, 2, bounds=bounds) == decision


def test_tombstone_and_newer_reinstatement_require_fresh_stability(gate, direct_vm):
    response(direct_vm, payload())
    gate.observe(EVENT, 0)
    direct_vm.warp("2026-12-08T08:01:00+00:00")
    gate.observe(EVENT, 1)
    assert decide(gate, 2) == "trigger_eligible"
    tombstone = {"type": "Feature", "id": EVENT, "properties": {"status": "deleted", "updated": REVISION + 3}}
    response(direct_vm, tombstone)
    gate.observe(EVENT, 2)
    assert decide(gate, 3) == "catalog_deleted"
    response(direct_vm, payload())
    with direct_vm.expect_revert("moved backward"):
        gate.observe(EVENT, 3)
    response(direct_vm, payload(updated=REVISION + 4))
    gate.observe(EVENT, 3)
    assert decide(gate, 4) == "awaiting_stability"


def test_outages_wrong_identity_and_conflicting_revision_do_not_refresh(gate, direct_vm):
    response(direct_vm, payload())
    gate.observe(EVENT, 0)
    for status in (404, 429, 503):
        response(direct_vm, {}, status=status)
        with direct_vm.expect_revert("catalog response unavailable"):
            gate.observe(EVENT, 1)
    response(direct_vm, payload(event="uswrongid"))
    with direct_vm.expect_revert("preferred event ID"):
        gate.observe(EVENT, 1)
    response(direct_vm, payload(mag=8.0))
    with direct_vm.expect_revert("conflicting values"):
        gate.observe(EVENT, 1)
    response(direct_vm, payload(updated=1796717000000))
    with direct_vm.expect_revert("newer than observation"):
        gate.observe(EVENT, 1)
    assert gate.get_checkpoint(EVENT)["sequence"] == "1"
    direct_vm.clear_mocks()
    with direct_vm.expect_revert("sequence mismatch"):
        gate.observe(EVENT, 0)
    direct_vm.warp("2026-12-08T07:59:59+00:00")
    with direct_vm.expect_revert("predates"):
        gate.observe(EVENT, 1)


def test_validator_rederives_fields_and_ignores_display_metadata(gate, direct_vm):
    response(direct_vm, payload())
    gate.observe(EVENT, 0)
    revised = payload(mag=6.491, lon=179.40001)
    revised["properties"]["place"] = "Different localized description"
    response(direct_vm, revised)
    assert direct_vm.run_validator() is True
    assert direct_vm.run_validator(leader_result=["reviewed", REVISION, ORIGIN, True, 1794000, 42000, "mww"]) is False
    response(direct_vm, payload(mag=6.50))
    assert direct_vm.run_validator() is False
    response(direct_vm, payload(updated=REVISION + 1))
    assert direct_vm.run_validator() is False


def test_invalid_bounds_and_event_identity(gate, direct_vm):
    with direct_vm.expect_revert("event ID"):
        gate.observe("us1?x=2", 0)
    for bounds in ("{}", "[1,2,3,true]", "[0,1,0,-1]", "[2000000,0,0,0]"):
        with direct_vm.expect_revert():
            decide(gate, 0, bounds=bounds)
    with direct_vm.expect_revert("out of range"):
        decide(gate, 0, stability=0)
    response(direct_vm, payload(kind="quarry blast"))
    with direct_vm.expect_revert("unsupported event"):
        gate.observe(EVENT, 0)


@pytest.mark.skipif(os.environ.get("USGS_LIVE_EXAMPLES") != "1", reason="requires network access to USGS")
@pytest.mark.parametrize("event,magnitude,region,decision", [
    ("us6000qw60", "880", "[1500000,450000,1750000,600000]", "trigger_eligible"),
    ("us7000pn9s", "770", "[1500000,450000,1750000,600000]", "outside_region"),
])
def test_live_catalog_observations(gate, direct_vm, event, magnitude, region, decision):
    def refresh():
        query = Request(API + event, headers={"Accept": "application/geo+json"})
        with urlopen(query, timeout=15) as reply:
            response(direct_vm, reply.read().decode(), event)

    refresh()
    gate.observe(event, 0)
    assert gate.get_checkpoint(event)["magnitude_centi"] == magnitude
    refresh()
    assert direct_vm.run_validator() is True
    direct_vm.warp("2026-12-08T08:01:05+00:00")
    gate.observe(event, 1)
    assert decide(gate, 2, event=event, magnitude=750, bounds=region) == decision
