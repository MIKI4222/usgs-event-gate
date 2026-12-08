# USGS Event Gate

USGS Event Gate gives incident review queues and seismic data pipelines a reproducible way to screen published earthquake events. Updates from the USGS earthquake catalog can change the location, magnitude or review status of an event. The contract stores consensus observations and reports whether a reviewed event stayed consistent across sufficiently separated observations and matches a caller's age, magnitude and region policy.

For example, a team can open an internal review ticket for an earthquake above its regional threshold, and attach the checkpoint sequence used by the rule. The result is suitable for catalog triage and retrospective workflows. Official emergency alerts and operational decisions continue to come from the relevant agencies and operators.

## Evidence and equivalence

1. The contract requests one GeoJSON feature through the USGS FDSN Event API, with deleted entries included where the catalog exposes them. The requested ID must be the preferred ID present in the feature.
2. The leader and validators fetch independently and derive a typed tuple containing the review status, USGS revision timestamp, origin timestamp, magnitude and magnitude type, longitude, and latitude. The validator checks every field against its own result. Display text, product lists, response ordering and depth do not enter the comparison.
3. Magnitude is represented in hundredths and coordinates in ten-thousandths of a degree, both using decimal round-half-even. Raw values must be inside the supported geographic or magnitude range before rounding. Policies operate on these published, normalized values.
4. The write rejects backward source revisions, contradictory values at the same source timestamp, implausibly future revisions, and stale sequence numbers. If a newer source revision preserves all compared event fields, the observation window continues. A change to any of those fields restarts it. An explicit deleted feature supersedes the old checkpoint. HTTP errors and malformed responses do not refresh it.

USGS is the authoritative catalog in this design. The validator set verifies agreement on independent readings of that catalog. The stability window describes the evidence present at the observed endpoints, and the catalog could have changed between them. [USGS catalog API](https://earthquake.usgs.gov/fdsnws/event/1/) · [GeoJSON detail format](https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson_detail.php) · [GenLayer Equivalence Principle](https://docs.genlayer.com/developers/intelligent-contracts/equivalence-principle)

## Interface and policies

| Method | Purpose |
| --- | --- |
| `observe(event_id, expected_sequence)` | Permissionless write returning the next sequence. Pass `0` for the first observation of a preferred USGS event ID. |
| `get_checkpoint(event_id)` | Returns the observed fields and stability interval. Numeric values are returned as decimal strings. Time fields ending in `_ms` are Unix milliseconds. Observation and stability fields use seconds. |
| `event_gate(event_id, expected_sequence, min_origin_ms, max_age_seconds, min_stability_seconds, min_magnitude_centi, bounds_json)` | Returns a deterministic routing decision for the supplied policy. |

- `max_age_seconds` accepts 60 to 86,400 seconds. `min_stability_seconds` accepts 60 to 604,800 seconds. The window only grows when a later write observes the same event fields. Waiting without a new observation does not grow it.
- The magnitude threshold is an integer from −300 to 1,200. For instance, `750` means M7.50. Review status must be `reviewed`.
- The lower bound on the earthquake origin time is inclusive. Pass `0` for historical review or a Unix millisecond cutoff for time-bounded workflows.
- Bounds are a JSON string with four integer values, `[west, south, east, north]`, in ten-thousandths of a degree. Bounds are inclusive. A west value greater than east spans the antimeridian. Use `[-1800000,-900000,1800000,900000]` for the whole globe.
- The gate returns `unobserved`, `checkpoint_changed`, `catalog_deleted`, `stale`, `awaiting_review`, `event_too_old`, `awaiting_stability`, `below_threshold`, `outside_region`, or `trigger_eligible`.

Reads that guide downstream actions should use finalized state. The consuming system can use the event ID and policy to deduplicate its own actions. The contract stores the current checkpoint per event and takes reports through explicit writes.

## Reproduce in Studio

Load [`contracts/usgs_event_gate.py`](contracts/usgs_event_gate.py), deploy without arguments, and choose **Full Consensus**. The examples use historic, reviewed events so a reviewer can run the same policy without waiting for a new earthquake.

1. Observe both event IDs with sequence `0`, and wait for finalization. Each current sequence should become `1`.
2. At least 60 seconds after the first observations, observe both IDs again with sequence `1`. After finalization, use sequence `2` in the gate.
3. Use `min_origin_ms=0`, `max_age_seconds=3600`, `min_stability_seconds=60`, `min_magnitude_centi=750` and the regional bounds `[1500000,450000,1750000,600000]`.

| USGS event | Reviewed magnitude | Expected gate result |
| --- | --- | --- |
| [Kamchatka `us6000qw60`](https://earthquake.usgs.gov/earthquakes/eventpage/us6000qw60/executive) | 8.8 | `trigger_eligible` |
| [Myanmar `us7000pn9s`](https://earthquake.usgs.gov/earthquakes/eventpage/us7000pn9s/executive) | 7.7 | `outside_region` |

Changing the magnitude cutoff to `900` blocks Kamchatka with `below_threshold`. A later material catalog revision resets the observed window regardless of prior results.

### Verified Studio Dev run

The [deployed instance](https://explorer-studio-next.genlayer.com/address/0xD1C3A1dBFcbc85446d8B090E34bC0C4516AC9220) was created in Full Consensus on 8 December 2026. The [deployment](https://explorer-studio-next.genlayer.com/tx/0x71db4db13da72d2df65388ab756c9b8db523efdd25930c26762e1b904fb3e8bd), [first observation](https://explorer-studio-next.genlayer.com/tx/0xfa0c2c86be8fd74bfc5cc46464b1dfa64661410faa11ca71031acde474157961) and [second observation](https://explorer-studio-next.genlayer.com/tx/0xbc38f4a344266af97faaa3936148131fe28df9e71398fa09f28e7307d4a8ed90) all finalized successfully from the same wallet.

Finalized reads for Kamchatka returned `awaiting_stability` at sequence `1` and `trigger_eligible` at sequence `2` under the recipe above. At sequence `2`, threshold `900` returned `below_threshold` and bounds `[900000,150000,1100000,300000]` returned `outside_region`.

## Run tests locally

Use Python 3.12 or later. The test suite covers independent validator matching, changed magnitudes, revision rollback, geofence boundaries, deleted events, outages, invalid inputs, and freshness.

```shell
python -m pip install -r requirements-dev.txt
python -m pytest -q
genvm-lint check contracts/usgs_event_gate.py
```

Set `USGS_LIVE_EXAMPLES=1` to fetch both real USGS GeoJSON examples and replay the contract and validator in GenLayer Direct Mode. The suite uses simulated block times to test the stability window.
