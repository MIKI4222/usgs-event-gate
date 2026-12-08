# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }

"""Consensus checkpoints and stability checks for reviewed USGS earthquake events."""

import datetime
import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN
from typing import Any

from genlayer import TreeMap, allow_storage, gl, i64, u64


USGS = "https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson&includedeleted=true&eventid="
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_U64 = (1 << 64) - 1
LON = 1_800_000
LAT = 900_000
MAX_CLOCK_SKEW_MS = 60_000


@allow_storage
@dataclass
class Checkpoint:
    sequence: u64
    checked_at: u64
    stable_since: u64
    source_updated_ms: u64
    origin_ms: u64
    magnitude_centi: i64
    longitude_e4: i64
    latitude_e4: i64
    magnitude_type: str
    status: str


def _event_id(value: str) -> str:
    value = value.strip().lower()
    if not re.fullmatch(r"[a-z0-9]{3,32}", value):
        raise gl.vm.UserError("Expected a bare USGS event ID")
    return value


def _now() -> int:
    return int(datetime.datetime.now(datetime.timezone.utc).timestamp())


def _timestamp(value: Any, field: str) -> int:
    if type(value) is not int or not 0 < value < (1 << 53):
        raise gl.vm.UserError(f"USGS: invalid {field} timestamp")
    return value


def _scaled(value: Any, low: int, high: int, scale: int, field: str) -> int:
    if type(value) not in (int, Decimal):
        raise gl.vm.UserError(f"USGS: invalid {field}")
    try:
        number = Decimal(value)
        if not number.is_finite() or not low <= number <= high:
            raise ValueError
        return int((number * scale).to_integral_value(rounding=ROUND_HALF_EVEN))
    except (InvalidOperation, ValueError):
        raise gl.vm.UserError(f"USGS: invalid {field}") from None


def _normalize(document: Any, event_id: str) -> tuple[str, int, int, int, int, int, str]:
    if not isinstance(document, dict) or document.get("type") != "Feature" or document.get("id") != event_id:
        raise gl.vm.UserError("USGS: expected a feature for the exact preferred event ID")
    properties = document.get("properties")
    if not isinstance(properties, dict):
        raise gl.vm.UserError("USGS: missing event properties")
    updated = _timestamp(properties.get("updated"), "update")
    status = properties.get("status")
    if status == "deleted":
        return "deleted", updated, 0, 0, 0, 0, ""
    if status not in ("automatic", "reviewed") or properties.get("type") != "earthquake":
        raise gl.vm.UserError("USGS: unsupported event type or review status")
    origin = _timestamp(properties.get("time"), "origin")
    if origin > updated:
        raise gl.vm.UserError("USGS: origin is newer than the catalog revision")
    magnitude_type = properties.get("magType")
    if not isinstance(magnitude_type, str) or not re.fullmatch(r"[a-zA-Z0-9]{1,12}", magnitude_type):
        raise gl.vm.UserError("USGS: missing or invalid magnitude type")
    geometry = document.get("geometry")
    coordinates = geometry.get("coordinates") if isinstance(geometry, dict) and geometry.get("type") == "Point" else None
    if not isinstance(coordinates, list) or len(coordinates) != 3:
        raise gl.vm.UserError("USGS: invalid event coordinates")
    return (
        status, updated, origin,
        _scaled(properties.get("mag"), -3, 12, 100, "magnitude"),
        _scaled(coordinates[0], -180, 180, 10_000, "longitude"),
        _scaled(coordinates[1], -90, 90, 10_000, "latitude"),
        magnitude_type.lower(),
    )


def _fetch(event_id: str) -> tuple[str, int, int, int, int, int, str]:
    response = gl.nondet.web.get(USGS + event_id, headers={"Accept": "application/geo+json, application/json"})
    if response.status != 200 or response.body is None or len(response.body) > MAX_RESPONSE_BYTES:
        raise gl.vm.UserError("USGS: catalog response unavailable")
    try:
        payload = json.loads(response.body, parse_float=Decimal)
    except (ValueError, RecursionError, InvalidOperation):
        raise gl.vm.UserError("USGS: invalid catalog JSON") from None
    return _normalize(payload, event_id)


def _bounds(value: str) -> tuple[int, int, int, int]:
    if len(value) > 90:
        raise gl.vm.UserError("Expected JSON bounds [west,south,east,north] in 1e-4 degrees")
    try:
        coordinates = json.loads(value)
    except (ValueError, RecursionError):
        raise gl.vm.UserError("Invalid policy bounds JSON") from None
    if not isinstance(coordinates, list) or len(coordinates) != 4 or any(type(x) is not int for x in coordinates):
        raise gl.vm.UserError("Expected four integer policy bounds")
    west, south, east, north = coordinates
    if not (-LON <= west <= LON and -LON <= east <= LON and -LAT <= south <= north <= LAT):
        raise gl.vm.UserError("Policy bounds out of range or latitude bounds reversed")
    return west, south, east, north


class UsgsEventGate(gl.Contract):
    events: TreeMap[str, Checkpoint]

    def __init__(self):
        pass

    @gl.public.write
    def observe(self, event_id: str, expected_sequence: u64) -> u64:
        event_id = _event_id(event_id)
        previous = self.events.get(event_id)
        seq = int(previous.sequence) if previous is not None else 0
        if expected_sequence != seq or seq == MAX_U64:
            raise gl.vm.UserError("Observation sequence mismatch or exhausted")
        checked_at = _now()
        if previous is not None and checked_at < previous.checked_at:
            raise gl.vm.UserError("Observation predates the current checkpoint")

        def leader() -> tuple[str, int, int, int, int, int, str]:
            return _fetch(event_id)

        def validator(proposal: gl.vm.Result) -> bool:
            try:
                actual = leader()
            except gl.vm.UserError as error:
                return isinstance(proposal, gl.vm.UserError) and error.message == proposal.message
            if not isinstance(proposal, gl.vm.Return):
                return False
            value = proposal.calldata
            return (isinstance(value, (list, tuple)) and len(value) == len(actual)
                    and all(type(left) is type(right) and left == right for left, right in zip(value, actual)))

        status, updated, origin, magnitude, longitude, latitude, mag_type = gl.vm.run_nondet_unsafe(leader, validator)
        if updated > checked_at * 1000 + MAX_CLOCK_SKEW_MS:
            raise gl.vm.UserError("USGS: catalog revision is newer than observation time")
        core = (status, origin, magnitude, longitude, latitude, mag_type)
        stable_since = checked_at
        if previous is not None:
            old_core = (previous.status, previous.origin_ms, previous.magnitude_centi,
                        previous.longitude_e4, previous.latitude_e4, previous.magnitude_type)
            if updated < previous.source_updated_ms:
                raise gl.vm.UserError("USGS: catalog revision moved backward")
            if updated == previous.source_updated_ms and core != old_core:
                raise gl.vm.UserError("USGS: conflicting values for the same catalog revision")
            if core == old_core:
                stable_since = int(previous.stable_since)
        next_seq = u64(seq + 1)
        self.events[event_id] = Checkpoint(next_seq, u64(checked_at), u64(stable_since), u64(updated),
                                         u64(origin), i64(magnitude), i64(longitude), i64(latitude), mag_type, status)
        return next_seq

    @gl.public.view
    def get_checkpoint(self, event_id: str) -> dict[str, str]:
        event_id = _event_id(event_id)
        item = self.events.get(event_id)
        if item is None:
            return {"event_id": event_id, "sequence": "0", "status": "unobserved"}
        return {
            "event_id": event_id,
            "sequence": str(item.sequence),
            "checked_at": str(item.checked_at),
            "stable_since": str(item.stable_since),
            "observed_stability_seconds": str(int(item.checked_at) - int(item.stable_since)),
            "source_updated_ms": str(item.source_updated_ms),
            "origin_ms": str(item.origin_ms),
            "magnitude_centi": str(item.magnitude_centi),
            "longitude_e4": str(item.longitude_e4),
            "latitude_e4": str(item.latitude_e4),
            "magnitude_type": item.magnitude_type,
            "status": item.status,
        }

    @gl.public.view
    def event_gate(
        self, event_id: str, expected_sequence: u64, min_origin_ms: u64, max_age_seconds: u64,
        min_stability_seconds: u64, min_magnitude_centi: i64, bounds_json: str,
    ) -> str:
        event_id = _event_id(event_id)
        west, south, east, north = _bounds(bounds_json)
        if not (60 <= max_age_seconds <= 86_400 and 60 <= min_stability_seconds <= 604_800
                and -300 <= min_magnitude_centi <= 1_200):
            raise gl.vm.UserError("Checkpoint age, stability interval or magnitude threshold out of range")
        item = self.events.get(event_id)
        if item is None:
            return "unobserved"
        if item.sequence != expected_sequence:
            return "checkpoint_changed"
        if item.status == "deleted":
            return "catalog_deleted"
        now = _now()
        if now < item.checked_at or now - item.checked_at > max_age_seconds:
            return "stale"
        if item.status != "reviewed":
            return "awaiting_review"
        if item.origin_ms < min_origin_ms:
            return "event_too_old"
        if item.checked_at - item.stable_since < min_stability_seconds:
            return "awaiting_stability"
        if item.magnitude_centi < min_magnitude_centi:
            return "below_threshold"
        if west <= east:
            inside_longitude = (west <= item.longitude_e4 <= east
                                or abs(item.longitude_e4) == LON and (west == -LON or east == LON))
        else:
            inside_longitude = item.longitude_e4 >= west or item.longitude_e4 <= east
        if not inside_longitude or not south <= item.latitude_e4 <= north:
            return "outside_region"
        return "trigger_eligible"
