# Remote inference simulation

The inference subsystem models a request sent from a satellite (or any other
`Platform`) to a model deployed on a remote `ComputeNode`.

```python
import networkx as nx

from sim import (
    Accelerator, ComputeNode, InferenceEngine, InferenceRequest,
    ModelInstance, ModelProfile, NetworkModel,
)

graph = nx.Graph()
graph.add_edge(
    satellite,
    ground_server,
    propagation_delay_ms=8.0,
    bandwidth_bps=100_000_000,
    loss_rate=0.0,
)

profile = ModelProfile(
    "vision-model",
    memory_gb=8,
    load_time_ms=500,
    prefill_ms_per_token=0.2,
    decode_ms_per_token=2.0,
)
server = ComputeNode(
    ground_server,
    accelerators=[Accelerator("GPU", memory_gb=24)],
    max_concurrency=4,
    batching_window_ms=5,
    max_batch_size=4,
)
server.deploy_model(ModelInstance(profile))

engine = InferenceEngine(NetworkModel(graph), [server])
engine.submit(InferenceRequest(satellite, "vision-model", 0, 512, 64, deadline_ms=5000))
metrics = engine.run()
print(metrics.summary())
```

`NetworkModel` accepts a `topology_provider(time_ms)` for dynamic topology.
Set `transfer_chunk_bytes` to allow a long transfer to keep delivered chunks
and reroute later chunks after the topology changes. Edge capacity is shared by
flows, so overlapping transfers accumulate queue delay. Loss invokes bounded
retries according to `max_retries`.

Compute nodes provide priority queues, concurrency limits, dynamic batching,
model cold starts, LRU-style cache eviction, and model migration. The default
scheduler minimizes estimated upload + queue + cold-start + execution + download
time. `select_replicas()` returns distinct ranked model replicas when an
experiment wants speculative or high-availability execution.
