import networkx as nx

from sim.compute import Accelerator, ComputeNode
from sim.engine import InferenceEngine
from sim.inference import ModelInstance, ModelProfile
from sim.traffic import NetworkModel
from sim.workload import InferenceRequest, RequestStatus


def build_engine(load_model=False):
    graph = nx.Graph()
    graph.add_edge(
        "satellite",
        "edge",
        propagation_delay_ms=10.0,
        bandwidth_bps=8_000_000,
        loss_rate=0.0,
    )
    profile = ModelProfile(
        "detector",
        memory_gb=2.0,
        load_time_ms=20.0,
        input_bytes_per_token=100.0,
        output_bytes_per_token=10.0,
        prefill_ms_per_token=1.0,
        decode_ms_per_token=2.0,
    )
    server = ComputeNode("edge", accelerators=[Accelerator("gpu", 8.0)], max_batch_size=2)
    server.deploy_model(ModelInstance(profile), load=load_model)
    return InferenceEngine(NetworkModel(graph), [server]), server


def test_end_to_end_inference_records_components():
    engine, _ = build_engine()
    request = InferenceRequest("satellite", "detector", 0.0, input_tokens=10, max_output_tokens=5)
    engine.submit(request)
    metrics = engine.run()

    assert request.status is RequestStatus.COMPLETED
    assert len(metrics.traces) == 1
    trace = metrics.traces[0]
    assert trace.upload_ms > 10.0
    assert trace.cold_start_ms == 20.0
    assert trace.inference_ms == 20.0
    assert trace.download_ms > 10.0
    assert metrics.summary()["completion_rate"] == 1.0


def test_deadline_timeout():
    engine, _ = build_engine()
    request = InferenceRequest(
        "satellite", "detector", 0.0, input_tokens=10, max_output_tokens=5, deadline_ms=5.0
    )
    engine.submit(request)
    engine.run()

    assert request.status is RequestStatus.FAILED
    assert "no reachable server" in request.failure_reason


def test_selects_faster_server():
    engine, slow = build_engine(load_model=True)
    fast = ComputeNode("near", accelerators=[Accelerator("gpu", 8.0)])
    fast.deploy_model(ModelInstance(slow.models["detector"].profile), load=True)
    engine.network.graph.add_edge("satellite", "near", propagation_delay_ms=1.0, bandwidth_bps=80_000_000)
    engine.servers.append(fast)
    request = InferenceRequest("satellite", "detector", 0.0, input_tokens=1, max_output_tokens=1)
    engine.submit(request)
    engine.run()

    assert request.selected_server is fast
