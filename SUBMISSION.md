# GenLayer Portal · Intelligent Contracts

**Title:** USGS Event Gate — reviewed earthquake checkpoints with regional policies

**Description:** USGS Event Gate helps incident review and seismic data workflows decide whether an authoritative earthquake record meets a regional rule. GenLayer validators independently query the USGS catalog and compare normalized revision timestamps, review status, magnitude and epicenter. The contract rejects revision rollback or conflicting data for the same catalog revision. It requires a reviewed event and two consistent observations separated by a caller-defined interval before the gate can pass. Operators also set freshness, magnitude, time-window and geographic bounds, including regions spanning the antimeridian. Tests cover live USGS examples, revisions, outages and policy boundaries.

**Evidence:** [Studio Dev contract](https://explorer-studio-next.genlayer.com/address/0xD1C3A1dBFcbc85446d8B090E34bC0C4516AC9220) · [First finalized observation](https://explorer-studio-next.genlayer.com/tx/0xfa0c2c86be8fd74bfc5cc46464b1dfa64661410faa11ca71031acde474157961) · [Second finalized observation](https://explorer-studio-next.genlayer.com/tx/0xbc38f4a344266af97faaa3936148131fe28df9e71398fa09f28e7307d4a8ed90)
