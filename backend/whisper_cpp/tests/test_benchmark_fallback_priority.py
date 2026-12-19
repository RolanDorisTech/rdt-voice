import json
import tempfile
from pathlib import Path

from hardware.benchmark import _fallback_candidate_key, _read_cache


def candidate(
    candidate_id,
    provider,
    *,
    identity_kind="pci-bdf",
    identity_value="0000:01:00.0",
    device_type="discrete",
    capability_score=0,
    memory=0,
    worker_variant="standard",
    selector="0",
):
    return {
        "candidate_id": candidate_id,
        "provider": provider,
        "identity_kind": identity_kind,
        "identity_value": identity_value,
        "device_type": device_type,
        "capability_score": capability_score,
        "dedicated_memory_bytes": memory,
        "worker_variant": worker_variant,
        "worker_path": "/workers/rdt_whisper_worker",
        "worker_sha256": "a" * 64,
        "runtime_selector": selector,
        "hardware_class": "test-hardware",
    }


def test_all_gpu_candidates_precede_cpu_even_when_cpu_has_higher_capability():
    items = [
        candidate("portable", "cpu", capability_score=999999),
        candidate("vulkan", "vulkan", capability_score=500),
        candidate("cuda", "cuda", capability_score=-1),
    ]
    ordered = sorted(items, key=_fallback_candidate_key)
    assert [item["candidate_id"] for item in ordered] == [
        "vulkan", "cuda", "portable"
    ]


def test_arm_dotprod_cpu_precedes_portable_cpu():
    items = [
        candidate("portable", "cpu", worker_variant="portable"),
        candidate("dotprod", "cpu", worker_variant="arm-dotprod"),
    ]
    ordered = sorted(items, key=_fallback_candidate_key)
    assert [item["candidate_id"] for item in ordered] == [
        "dotprod", "portable"
    ]


def test_discrete_precedes_integrated_within_same_provider():
    items = [
        candidate("integrated", "vulkan", device_type="integrated",
                  capability_score=9999),
        candidate("discrete", "vulkan", device_type="discrete",
                  capability_score=0, memory=8 * 1024**3),
    ]
    ordered = sorted(items, key=_fallback_candidate_key)
    assert [item["candidate_id"] for item in ordered] == [
        "discrete", "integrated"
    ]


def test_stable_identity_not_runtime_selector_breaks_ties():
    first = candidate(
        "candidate-z", "vulkan",
        identity_kind="vulkan-device-uuid",
        identity_value="0" * 31 + "1",
        selector="99",
    )
    second = candidate(
        "candidate-a", "vulkan",
        identity_kind="vulkan-device-uuid",
        identity_value="0" * 31 + "2",
        selector="0",
    )
    ordered = sorted([second, first], key=_fallback_candidate_key)
    assert [item["candidate_id"] for item in ordered] == [
        "candidate-z", "candidate-a"
    ]

def test_measured_cache_rejects_a_run_with_only_one_qualified_candidate():
    current = candidate("cached-vulkan", "vulkan")
    report = {
        "schema": 1,
        "completed": True,
        "completion_schema": 1,
        "cache_key": "exact-context-key",
        "status": "measured",
        "selection_kind": "measured",
        "selected_candidate_id": current["candidate_id"],
        "selected_candidate": dict(current),
        "candidate_results": [
            {
                "candidate_id": current["candidate_id"],
                "status": "qualified",
            }
        ],
    }

    with tempfile.TemporaryDirectory(prefix="rdt-cache-one-winner-") as directory:
        cache_path = Path(directory) / "benchmark.json"
        cache_path.write_text(json.dumps(report), encoding="utf-8")
        assert _read_cache(cache_path, "exact-context-key", [current]) is None


def test_provisional_first_start_report_is_never_a_measured_cache_hit():
    report = {
        "schema": 1,
        "completed": True,
        "completion_schema": 1,
        "cache_key": "exact-context-key",
        "status": "provisional",
        "selection_kind": "provisional",
    }

    with tempfile.TemporaryDirectory(prefix="rdt-cache-provisional-") as directory:
        cache_path = Path(directory) / "benchmark.json"
        cache_path.write_text(json.dumps(report), encoding="utf-8")
        assert _read_cache(cache_path, "exact-context-key", []) is None
