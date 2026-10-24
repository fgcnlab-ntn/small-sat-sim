# Experiment
- Compare rtt between LLM on satellite and LLM at ground station (Taipei)
- user at sea area, so the base station is LEO satellite

# TODO
- [x] add `evaluation.py`
- [x] add estimated processing time
- [x] record the current user access satellite
- routing policy need to improved
- using starlink topology
- considering difference between mobile device and ground station
- considering scenario of space datacenter

## 參數
- Packet bandwdth
- Rule for packet queuning (FIFO)
- Delay
  - Transmission
  - Propagation
  - Processing
- Routing
  - Dijkestra
- Gemma3 workload
  - tflops 18.4131960054605

## LLM placement latency experiment

Run from this checkout (Python 3.12+, dependencies installed with `uv sync`):

```sh
uv run python main.py --config config.json
uv run python -m unittest discover -s tests -v
```

Configuration paths are relative to the configuration file. The experiment uses
precomputed satellite/ground coordinates; it does not regenerate MATLAB data.
`experiment.user_gs_id=1` is the Pacific user (0°, −150°), and
`experiment.taipei_gs_id=0` is Taipei. The compute satellite is the closest
satellite at simulation start, even if it is not visible, and keeps its ID.
The user's access satellite is independently selected every second from visible
satellites, with satellite ID breaking distance ties. Visibility retains the
existing 15° ground elevation mask and 80 km ISL clearance.

`experiment.isl_policy` selects the ISL topology:

- `visible_matching` (current configuration): retain visible intra-plane ring
  neighbors, and match visible satellites across each pair of adjacent planes.
  Each satellite gets at most one peer in each adjacent plane. Matching maximizes
  the number of links first, then minimizes total distance; satellite indices and
  sorted edge insertion provide reproducible selection. Recompute every second.
- `walker_grid`: the original same-slot cross-plane grid, for baseline comparison.
  Configurations omitting `isl_policy` retain this original policy.

Both policies retain the existing visibility checks and use at most four ISL
neighbors per satellite; ground access uses separate terminals. Cross-plane
matching models steerable terminals with instantaneous reassignment; acquisition
and tracking delays are not modeled. Changing peers can drop in-flight packets.
ISLs do not provide access when the user or Taipei has no visible satellite. Taipei connects to all visible satellites. Neither ground endpoint can
relay other traffic. Dijkstra minimizes geometric distance. After each topology
snapshot, the experiment calls `LinkManager.update_routing_table()`; connectivity
checks and packets both use `LinkManager.route()` and its cached table. Endpoint
restrictions are handled by the existing `DijkstraRoutingPolicy` through the
`endpoint_only` node attribute. Independent runs
share geometry and routes, but never packet queues, random generators, or compute
resources. Topology updates precede packet events at integer-second boundaries.
The observation interval is half open: events exactly at stop time are excluded.

`experiment` controls the effective capacities in TFLOP/s, request interval,
request/response sizes, fragment size (at most 1500 bytes), FIFO packet limit,
seed, link rates, workload CSV and output directory. The older top-level `link`
section is not used by this experiment; directional rates come from
`experiment.links`. Loss and extra fixed link delay are zero. A single FIFO
compute server processes requests at each deployment. First packet loss fails
the request; remaining injected fragments can still occupy the network, with no
retransmission. Inference starts only after every request fragment arrives.

The first ten workload rows cycle across requests. CSV `tflops` denotes **TFLOP
per request**, not TFLOP/s. Inference seconds = workload TFLOP / effective
TFLOP/s. These are estimates, not measured hardware latency; the model omits
memory bandwidth, model loading, streaming tokens and background traffic.
The 1 MiB request and 1 KiB reply are synthetic VQA payload assumptions.

Each execution creates a timestamped directory under `output/llm_experiment/`:

- `requests.csv`: request outcomes, timestamps, workload, compute/access nodes,
  request/response network delays, inference wait/service, and latency components.
- `summary.csv`: success rate (all requests in denominator), successful-request
  mean/p50/p95, and failed/incomplete counts for each of the six settings.
- `paired_requests.csv`: nine capacity pairings per request; negative
  `satellite_minus_ground_ms` means the satellite completed faster.
- `comparisons.csv`: mean/p50/p95 of paired successful latency differences.
- `topology.csv`: per-second access satellite, directed-link count, Taipei
  visibility count, undirected cross-plane ISL count, connectivity classification
  and the shortest user-to-Taipei path (JSON). `no_user_access` takes precedence,
  followed by `no_taipei_access`, `isl_disconnected`, or `connected`.
  This is instantaneous connectivity, not a guarantee that a request will finish
  before links change. Sparse-constellation outages remain failures.
- `experiment.json`: configuration, selected compute satellite, duration and
  SHA-256 hashes of the input files.

For each completed transfer, propagation/transmission/FIFO/fixed-delay components
are measured on its **last arriving fragment**. Summing every fragment's duration
would overcount parallel work. The critical fragment's FIFO wait includes time
spent behind earlier fragments, so its components sum to transfer completion
latency. Request and reply components plus compute wait/service sum to total
latency. Paths are JSON lists of distinct observed packet paths, not a complete
packet trace. Partial requests have blank total delay; unfinished work at the end
is `incomplete`, and delay percentiles include successes only. Empty successful
sets have blank statistics. Zero success is a valid result for this constellation.

With `visible_matching`, the supplied 40-satellite dataset has this route at
simulation time 0 (the `sat_13` → `sat_21` hop crosses orbital planes):

```text
Pacific user (gs_1) → sat_15 → sat_14 → sat_13 → sat_21 → Taipei (gs_0)
```

Verify the ISL behavior with:

```sh
uv run python -m unittest discover -s tests -v
```

This policy repairs cross-plane connectivity during simultaneous ground coverage.
It does not make the sparse constellation provide continuous ocean coverage.
