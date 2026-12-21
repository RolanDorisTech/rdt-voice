"""First-start benchmark orchestration and private report persistence."""
from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping


class _FirstStartCancellationFile:
    """Poll a native-owned marker without introducing a second runner."""

    def __init__(self, path: Path | None):
        self.path = path
        if path is not None and path.is_symlink():
            raise ValueError("first_start_cancel_path_is_symlink")

    def is_set(self) -> bool:
        if self.path is None:
            return False
        try:
            return self.path.is_file()
        except OSError:
            return False

    def reason(self) -> str | None:
        """Return the native cancellation reason; unknown markers fail closed."""
        if self.path is None:
            return None
        try:
            if self.path.is_symlink():
                return "unknown"
            if not self.path.is_file():
                return None
            value = self.path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            return "unknown"
        return value if value in {"start-now", "shutdown"} else "unknown"


def _first_start_cancel_was_shutdown(
    cancel_event: _FirstStartCancellationFile,
) -> bool:
    reason = cancel_event.reason()
    # Start Now is an intentional resumable checkpoint. Shutdown and any
    # unrecognized cancellation marker are interruptions, not user checkpoints.
    return reason is not None and reason != "start-now"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_first_start_runtime_identity(candidates, cpu_worker_path=None):
    """Build the canonical runtime and packaged-worker identity."""
    worker_file_set = {
        str(Path(item["worker_path"]).resolve())
        for item in candidates
        if item.get("worker_path") and Path(item["worker_path"]).is_file()
    }
    if cpu_worker_path:
        cpu_path = Path(cpu_worker_path).expanduser()
        if cpu_path.is_file():
            worker_file_set.add(str(cpu_path.resolve()))

    worker_hashes = [
        (filename, _sha256(Path(filename)))
        for filename in sorted(worker_file_set)
    ]
    worker_hash_by_path = dict(worker_hashes)

    for candidate in candidates:
        raw_path = candidate.get("worker_path")
        if not raw_path:
            continue
        resolved = str(Path(raw_path).resolve())
        if resolved in worker_hash_by_path:
            candidate["worker_sha256"] = worker_hash_by_path[resolved]
        name = Path(resolved).name.lower()
        candidate["worker_variant"] = (
            "arm-dotprod" if "dotprod" in name else
            "cuda" if "cuda" in name else
            "vulkan" if "vulkan" in name else
            "cpu" if name.startswith("rdt_whisper_worker") else
            "custom"
        )
        if candidate.get("provider") == "cpu" and not candidate.get("hardware_class"):
            candidate["hardware_class"] = f"cpu:{platform.machine().lower()}"

    runtime_keys = (
        "candidate_id", "provider", "identity_kind", "identity_value",
        "driver", "driver_version", "runtime_version", "hardware_signature",
        "runtime_identity_kind", "runtime_identity_value",
        "runtime_selector_kind", "runtime_selector", "device", "device_type",
        "worker_variant",
    )
    runtime_description = {
        "platform": sys.platform,
        "platform_release": platform.release(),
        "platform_version": platform.version(),
        "machine": platform.machine(),
        "candidates": [
            {key: item.get(key) for key in runtime_keys}
            for item in candidates
            if not item.get("_first_start_synthetic", False)
        ],
    }
    return {
        "runtime_fingerprint": hashlib.sha256(
            json.dumps(runtime_description, sort_keys=True).encode("utf-8")
        ).hexdigest(),
        "worker_build": hashlib.sha256(
            json.dumps(worker_hashes, sort_keys=True).encode("utf-8")
        ).hexdigest(),
        "worker_hashes": worker_hashes,
        "candidates": candidates,
    }



MANUAL_BENCHMARK_FIXTURE_SPECS = {
    "12s": {
        "fixture_id": "rdt-user-voice-first-run-12s-v1",
        "relative_path": Path("first-run-benchmark/audio.wav"),
        "sha256": "55c7b7d3b127a50ce6943a08e0078ff3aa67f42ca926814201a819654914450a",
        "duration_seconds": 12.0294375,
    },
    "21s": {
        "fixture_id": "rdt-user-voice-manual-21s-v1",
        "relative_path": Path("benchmark/user-voice-21s.wav"),
        "sha256": "060ce7a72e16521bb90a646015b27bc714c662a155f3bd78371ed66c264d1938",
        "duration_seconds": 20.72575,
    },
}


def _benchmark_resource_roots() -> list[Path]:
    roots: list[Path] = []
    explicit = os.environ.get("RDT_BENCHMARK_RESOURCE_DIR", "").strip()
    if explicit:
        roots.append(Path(explicit).expanduser())
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))
    executable_parent = Path(sys.executable).resolve().parent
    roots.extend((
        executable_parent,
        executable_parent.parent,
        executable_parent.parent / "Resources",
        executable_parent / "resources",
        Path(__file__).resolve().parents[1],
        Path(__file__).resolve().parents[2],
        Path(__file__).resolve().parents[2] / "rdt_connect" / "src-tauri" / "resources",
        Path.cwd() / "rdt_connect" / "src-tauri" / "resources",
    ))
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root.expanduser().resolve())
        if key not in seen:
            seen.add(key)
            unique.append(Path(key))
    return unique


def locate_manual_fixture(fixture: str) -> Path:
    spec = MANUAL_BENCHMARK_FIXTURE_SPECS.get(fixture)
    if spec is None:
        raise ValueError("manual_benchmark_fixture_invalid")
    for root in _benchmark_resource_roots():
        candidate = root / spec["relative_path"]
        if not candidate.is_file():
            continue
        if _sha256(candidate) != spec["sha256"]:
            raise ValueError("benchmark_fixture_hash_mismatch")
        import wave
        try:
            with wave.open(str(candidate), "rb") as audio:
                duration = audio.getnframes() / audio.getframerate()
                valid = (
                    audio.getnchannels() == 1
                    and audio.getframerate() == 16000
                    and abs(duration - spec["duration_seconds"]) <= 0.001
                )
        except (OSError, EOFError, wave.Error):
            valid = False
        if not valid:
            raise ValueError("benchmark_fixture_format_invalid")
        return candidate.resolve(strict=True)
    raise FileNotFoundError("benchmark_fixture_missing:" + fixture)


def locate_fixture() -> Path:
    # The mandatory first-start fixture is the pinned owner recording.
    try:
        return locate_manual_fixture("12s")
    except FileNotFoundError:
        # Preserve source-only test/development compatibility. Release packaging
        # tests separately require the pinned resource to be present.
        filename = "smoke-multilingual-16k-mono.wav"
        for root in _benchmark_resource_roots():
            for candidate in (
                root / "rdt_benchmark_fixture.wav",
                root / "tests" / "fixtures" / filename,
                root / "whisper_cpp" / "tests" / "fixtures" / filename,
                root / "backend" / "whisper_cpp" / "tests" / "fixtures" / filename,
            ):
                if candidate.is_file():
                    return candidate.resolve()
    raise FileNotFoundError("bundled_benchmark_fixture_missing")



class BenchmarkAlreadyRunningError(RuntimeError):
    """Another process currently owns this benchmark profile."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_json_object(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


FIRST_START_RETRY_LIMIT = 2


def _first_start_attempt_state_path(profile_path: Path) -> Path:
    profile = Path(profile_path)
    return profile.with_name(profile.name + ".attempt-state.json")


def _load_interrupted_attempt_state(path: Path) -> dict[str, Any]:
    value = _load_json_object(path)
    if not isinstance(value, dict) or value.get("schema") != 1:
        value = {}

    def read_count(key: str) -> int:
        count = value.get(key, 0)
        if type(count) is not int or count < 0:
            return 0
        return min(count, FIRST_START_RETRY_LIMIT)

    interrupted = read_count("interrupted_attempts")
    unqualified = read_count("unqualified_comparisons")
    return {
        "schema": 1,
        "interrupted_attempts": interrupted,
        "unqualified_comparisons": unqualified,
        "last_interrupted_run_id": value.get("last_interrupted_run_id"),
        "last_unqualified_run_id": value.get("last_unqualified_run_id"),
        "disabled": (
            value.get("disabled") is True
            or interrupted + unqualified >= FIRST_START_RETRY_LIMIT
        ),
    }


def _record_interrupted_attempt(
    path: Path, run_id: str | None = None
) -> dict[str, Any]:
    state = _load_interrupted_attempt_state(path)
    if state["disabled"]:
        return state
    if run_id and state.get("last_interrupted_run_id") == run_id:
        return state
    state["interrupted_attempts"] = min(
        FIRST_START_RETRY_LIMIT, state["interrupted_attempts"] + 1
    )
    state["last_interrupted_run_id"] = run_id or None
    state["disabled"] = (
        state["interrupted_attempts"] + state["unqualified_comparisons"]
        >= FIRST_START_RETRY_LIMIT
    )
    write_json_private(path, state)
    return state


def _record_unqualified_comparison(
    path: Path, run_id: str | None = None
) -> dict[str, Any]:
    state = _load_interrupted_attempt_state(path)
    if state["disabled"]:
        return state
    if run_id and state.get("last_unqualified_run_id") == run_id:
        return state
    state["unqualified_comparisons"] = min(
        FIRST_START_RETRY_LIMIT, state["unqualified_comparisons"] + 1
    )
    state["last_unqualified_run_id"] = run_id or None
    state["disabled"] = (
        state["interrupted_attempts"] + state["unqualified_comparisons"]
        >= FIRST_START_RETRY_LIMIT
    )
    write_json_private(path, state)
    return state


def _clear_interrupted_attempts(path: Path) -> dict[str, Any]:
    state = _load_interrupted_attempt_state(path)
    if state["disabled"]:
        return state
    state.update({
        "interrupted_attempts": 0,
        "unqualified_comparisons": 0,
        "last_interrupted_run_id": None,
        "last_unqualified_run_id": None,
    })
    write_json_private(path, state)
    return state


def _finalize_shutdown_interruption(
    attempt_state_path: Path,
    report_path: Path,
    marker_path: Path,
    report: dict[str, Any],
    run_id: str,
) -> dict[str, Any]:
    """Persist shutdown interruption before retiring its running marker."""
    state = _record_interrupted_attempt(attempt_state_path, run_id)
    report["reason"] = "first_start_interrupted_by_app_shutdown"
    report["retry_state"] = state
    write_json_private(report_path, report)
    # If either durable write fails, leave the running marker for recovery.
    _remove_run_marker(marker_path)
    return state


def _first_start_marker_was_interrupted(
    marker_path: Path,
    previous_report: Mapping[str, Any] | None,
) -> bool:
    if marker_path.exists():
        marker = _load_json_object(marker_path)
        if marker is not None and marker.get("status") == "checkpointed":
            return False
        if (
            marker is not None
            and isinstance(previous_report, Mapping)
            and marker.get("run_id")
            and marker.get("run_id") == previous_report.get("run_id")
            and previous_report.get("completed") is True
        ):
            # The report was durably published; a process exit during marker
            # cleanup is not an interruption. A completed unqualified report
            # is accounted separately and idempotently on the next launch.
            return False
        if marker is None:
            return True
        return marker.get("status") in {"preparing", "running"} or (
            marker.get("status") not in {"checkpointed", "completed"}
        )
    return (
        isinstance(previous_report, Mapping)
        and previous_report.get("status") == "running"
        and previous_report.get("completed") is not True
    )


def _report_is_unqualified_comparison(report: Mapping[str, Any] | None) -> bool:
    return bool(
        isinstance(report, Mapping)
        and report.get("completed") is True
        and report.get("unqualified_comparison") is True
    )


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    try:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError:
        pass


@contextmanager
def _profile_run_lock(profile_path: Path):
    """Acquire a nonblocking OS lock, released automatically after process death."""
    profile = Path(profile_path).expanduser().resolve()
    profile.parent.mkdir(parents=True, exist_ok=True)
    lock_path = profile.with_name(profile.name + ".lock")
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    stream = os.fdopen(descriptor, "r+b", buffering=0)
    locked = False
    try:
        if os.fstat(stream.fileno()).st_size == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise BenchmarkAlreadyRunningError("benchmark_profile_locked") from exc
        else:
            import fcntl
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise BenchmarkAlreadyRunningError("benchmark_profile_locked") from exc
        locked = True
        yield
    finally:
        if locked:
            try:
                if os.name == "nt":
                    import msvcrt
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        stream.close()


def _remove_run_marker(path: Path) -> None:
    try:
        path.unlink()
        _fsync_directory(path.parent)
    except FileNotFoundError:
        pass


def write_json_private(path: Path, value: Mapping[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    payload = (json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8")
    descriptor = None
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = None
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        _fsync_directory(path.parent)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass



def provisional_report(reason: str) -> dict[str, Any]:
    return {
        "schema": 1,
        "status": "provisional",
        "selection_kind": "provisional",
        "selected_candidate_id": None,
        "selected_runtime": None,
        "reason": reason[:160],
        "candidate_results": [],
        "excluded_candidates": [],
    }


CPU_READINESS_TIMEOUT_ENV = "RDT_BENCHMARK_CPU_READINESS_TIMEOUT_SECONDS"
FIRST_START_SESSION_TIMEOUT_ENV = "RDT_BENCHMARK_SESSION_TIMEOUT_SECONDS"
FIRST_START_SESSION_TIMEOUT_MAX_SECONDS = 180.0
FIRST_START_NEW_CANDIDATE_RESERVE_SECONDS = 15.0


def _configured_first_start_session_timeout_seconds() -> float:
    """Accept a native-provided remaining budget, never exceeding 180 seconds."""
    raw = os.environ.get(FIRST_START_SESSION_TIMEOUT_ENV, "").strip()
    if not raw:
        return FIRST_START_SESSION_TIMEOUT_MAX_SECONDS
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("first_start_session_timeout_configuration_invalid") from None
    if (
        not math.isfinite(value)
        or value <= 0
        or value > FIRST_START_SESSION_TIMEOUT_MAX_SECONDS
    ):
        raise ValueError("first_start_session_timeout_configuration_invalid")
    return value


def _configured_cpu_readiness_timeout_seconds() -> float | None:
    """Return an explicitly configured cap; no unmeasured default is allowed."""
    raw = os.environ.get(CPU_READINESS_TIMEOUT_ENV, "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("cpu_readiness_timeout_configuration_invalid") from None
    if not math.isfinite(value) or value <= 0 or value >= 180.0:
        raise ValueError("cpu_readiness_timeout_configuration_invalid")
    return value


def _portable_cpu_readiness_candidate(
    worker_paths: Iterable[str | Path],
) -> dict[str, Any] | None:
    expected = "rdt_whisper_worker.exe" if os.name == "nt" else "rdt_whisper_worker"
    for raw_worker in worker_paths:
        worker = Path(raw_worker).expanduser()
        if worker.name.casefold() != expected.casefold():
            continue
        try:
            worker = worker.resolve(strict=True)
        except OSError:
            continue
        if not worker.is_file() or not os.access(worker, os.X_OK):
            continue
        return {
            "candidate_id": f"{worker.stem}:cpu:host",
            "provider": "cpu",
            "device": "CPU (portable fallback)",
            "identity_kind": "cpu",
            "identity_value": "host",
            "worker_path": str(worker),
            "runtime_selector": None,
            "runtime_selector_kind": None,
            "eligible": True,
            "fallback_usable": False,
            "_first_start_synthetic": True,
        }
    return None


def _usable_successful_profile(report: Mapping[str, Any]) -> bool:
    if (
        report.get("completed") is not True
        or report.get("completion_schema") != 1
        or str(report.get("status") or "").lower()
            in {"failed", "incomplete", "running", "not-required"}
    ):
        return False
    profile = report.get("engine_profile")
    selected = report.get("selected_runtime")
    if (
        not isinstance(profile, dict)
        or profile.get("schema") != 1
        or profile.get("completed") is not True
        or not isinstance(selected, dict)
        or str(profile.get("selection_kind") or "").lower() in {"", "none"}
    ):
        return False
    if str(selected.get("provider") or "").lower() not in {"cpu", "cuda", "vulkan"}:
        return False
    if not str(selected.get("identity_kind") or "").strip():
        return False
    if not str(selected.get("identity_value") or "").strip():
        return False
    if not str(selected.get("worker_path") or "").strip():
        return False
    digest = str(selected.get("worker_sha256") or "").lower()
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        return False
    for key in ("model_sha256", "runtime_fingerprint", "worker_build", "fixture_sha256"):
        value = str(profile.get(key) or "").lower()
        if len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
            return False
    return True


def _persist_last_successful_engine_profile(
    report_file: Path, report: Mapping[str, Any]
) -> bool:
    if not _usable_successful_profile(report):
        return False
    last_good = report_file.with_name(
        f"{report_file.stem}-last-successful{report_file.suffix}"
    )
    write_json_private(last_good, dict(report))
    return True


def _best_partial_qualified_candidate(
    candidates: list[Mapping[str, Any]], results: Any
) -> Mapping[str, Any] | None:
    """Choose the first qualified candidate in hardware-priority order."""
    import math

    if not isinstance(results, list):
        return None

    results_by_id = {
        str(item.get("candidate_id") or ""): item
        for item in results
        if isinstance(item, Mapping) and item.get("candidate_id")
    }

    for candidate in candidates:
        if not isinstance(candidate, Mapping):
            continue
        candidate_id = str(candidate.get("candidate_id") or "")
        result = results_by_id.get(candidate_id)
        if not isinstance(result, Mapping):
            continue
        if result.get("status") != "qualified" or result.get("transcript_valid") is not True:
            continue
        if not isinstance(result.get("segment_count"), int) or result["segment_count"] < 1:
            continue
        if not isinstance(result.get("repetitions"), int) or result["repetitions"] < 2:
            continue
        try:
            median = float(result.get("median_inference_ms"))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(median) or median <= 0:
            continue

        digest = str(candidate.get("worker_sha256") or "").lower()
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            continue
        if not str(candidate.get("identity_kind") or "").strip():
            continue
        if not str(candidate.get("identity_value") or "").strip():
            continue
        return candidate

    return None



def _identity_verified_first_start_candidates(
    candidates: Iterable[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    """Return every eligible candidate accepted by the benchmark identity gate."""
    from .benchmark import _candidate_identity_valid

    verified = []
    for candidate in candidates:
        if not isinstance(candidate, Mapping) or not candidate.get("eligible", True):
            continue
        try:
            if _candidate_identity_valid(candidate):
                verified.append(candidate)
        except (TypeError, ValueError):
            continue
    return verified


def _gpu_first_start_candidates(
    candidates: Iterable[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    """Keep verified GPU providers in the first-start comparative benchmark."""
    return [
        candidate
        for candidate in candidates
        if isinstance(candidate, Mapping)
        and str(candidate.get("provider", "")).strip().lower()
        in {"cuda", "vulkan"}
    ]
def _cpu_readiness_fallback_allowed(
    cpu_readiness: Mapping[str, Any],
    has_pending_gpu_candidates: bool,
) -> bool:
    """Permit CPU fallback only after verified readiness and GPU exhaustion."""
    return (
        isinstance(cpu_readiness, Mapping)
        and cpu_readiness.get("verified") is True
        and has_pending_gpu_candidates is False
    )

def _first_qualified_priority_candidate(
    candidate_by_id: Mapping[str, Mapping[str, Any]],
    qualified_ids: set[str],
    candidate_order: Any,
) -> Mapping[str, Any] | None:
    """Choose the first qualified candidate in deterministic hardware order."""
    if not isinstance(candidate_order, list):
        return None
    for ordered_item in candidate_order:
        if not isinstance(ordered_item, Mapping):
            continue
        candidate_id = str(ordered_item.get("candidate_id") or "")
        candidate = candidate_by_id.get(candidate_id)
        if candidate_id in qualified_ids and candidate is not None:
            return candidate
    return None


def execute_first_start_benchmark(
    model_path: Path,
    model_id: str,
    worker_paths: Iterable[str | Path],
    profile_path: Path,
    report_path: Path,
) -> dict[str, Any]:
    """Run a locked first-start session with durable interrupted-run recovery."""
    from .benchmark import _cache_key, run_first_start_benchmark
    from .discovery import discover_hardware_candidates
    from .runner import run_candidate_benchmark, run_cpu_readiness

    session_budget_seconds = _configured_first_start_session_timeout_seconds()
    session_deadline = time.monotonic() + session_budget_seconds
    model = Path(model_path).expanduser().resolve(strict=True)
    profile = Path(profile_path).expanduser().resolve()
    report_file = Path(report_path).expanduser().resolve()
    profile.parent.mkdir(parents=True, exist_ok=True)
    report_file.parent.mkdir(parents=True, exist_ok=True)
    last_good = report_file.with_name(
        f"{report_file.stem}-last-successful{report_file.suffix}"
    )
    # Migrate an older completed report before the latest-attempt file is replaced.
    if not last_good.exists() and report_file.is_file():
        try:
            previous = json.loads(report_file.read_text(encoding="utf-8"))
            if isinstance(previous, dict) and _usable_successful_profile(previous):
                write_json_private(last_good, previous)
        except (OSError, UnicodeError, json.JSONDecodeError):
            pass
    marker = profile.with_name(profile.name + ".running")
    attempt_state_path = _first_start_attempt_state_path(profile)
    requested_run_id = os.environ.get("RDT_BENCHMARK_RUN_ID", "").strip()
    valid_run_id = (
        bool(requested_run_id)
        and len(requested_run_id) <= 128
        and all(char.isalnum() or char in "-_" for char in requested_run_id)
    )
    run_id = requested_run_id if valid_run_id else uuid.uuid4().hex
    worker_paths_list = list(worker_paths)

    # Lock covers discovery, inference, profile-cache write and report publish.
    with _profile_run_lock(profile):
        previous_report = _load_json_object(report_file)
        marker_value = _load_json_object(marker) if marker.exists() else None
        recovered = marker.exists() or (
            previous_report is not None
            and previous_report.get("status") == "running"
            and previous_report.get("completed") is not True
        )
        attempt_state = _load_interrupted_attempt_state(attempt_state_path)
        retry_state_write_failed = False

        if _report_is_unqualified_comparison(previous_report):
            try:
                attempt_state = _record_unqualified_comparison(
                    attempt_state_path,
                    str(previous_report.get("run_id") or "") or None,
                )
            except OSError as exc:
                retry_state_write_failed = True
                print(
                    "[RDT Connect] Could not persist the completed comparison "
                    f"failure count ({type(exc).__name__}); skipping mandatory retry."
                )

        if _first_start_marker_was_interrupted(marker, previous_report):
            interrupted_run_id = (
                marker_value.get("run_id") if isinstance(marker_value, dict) else None
            ) or (
                str(previous_report.get("run_id") or "")
                if isinstance(previous_report, Mapping) else ""
            )
            try:
                attempt_state = _record_interrupted_attempt(
                    attempt_state_path, interrupted_run_id or None
                )
            except OSError as exc:
                retry_state_write_failed = True
                print(
                    "[RDT Connect] Could not persist the interrupted benchmark "
                    f"count ({type(exc).__name__}); skipping mandatory retry."
                )

        disabled_for_this_start = attempt_state["disabled"] or retry_state_write_failed
        started_at = _utc_now()
        progress_raw = os.environ.get("RDT_BENCHMARK_PROGRESS_PATH", "").strip()
        progress_file = Path(progress_raw).expanduser().resolve() if progress_raw else None
        cancel_raw = os.environ.get("RDT_BENCHMARK_CANCEL_PATH", "").strip()
        cancel_file = Path(cancel_raw).expanduser() if cancel_raw else None
        cancel_event = _FirstStartCancellationFile(cancel_file)

        def report_progress(event: Mapping[str, Any]) -> None:
            if progress_file is None:
                return
            payload = {
                "schema": 1,
                "run_id": run_id,
                "updated_at": _utc_now(),
                **dict(event),
            }
            try:
                write_json_private(progress_file, payload)
            except OSError:
                pass

        if disabled_for_this_start:
            skipped_report = {
                "schema": 1,
                "status": "skipped-after-retry-limit",
                "selection_kind": "capability-fallback",
                "completed": True,
                "completion_schema": 1,
                "completed_at": _utc_now(),
                "run_id": run_id,
                "reason": (
                    "retry_state_unavailable"
                    if retry_state_write_failed
                    else "mandatory_benchmark_disabled_after_two_failed_attempts"
                ),
                "retry_state": attempt_state,
                "candidate_results": [],
                "candidate_order": [],
                "excluded_candidates": [],
                "pending_candidate_ids": [],
                "selected_candidate_id": None,
                "selected_runtime": None,
                "engine_profile": None,
                "partial_engine_profile": None,
            }
            write_json_private(report_file, skipped_report)
            if not retry_state_write_failed:
                _remove_run_marker(marker)
            report_progress({
                "phase": "benchmark-skipped",
                "status": skipped_report["status"],
                "selection_kind": "capability-fallback",
                "reason": skipped_report["reason"],
            })
            return skipped_report

        report_progress({"phase": "cpu-readiness"})
        write_json_private(marker, {
            "schema": 1,
            "status": "preparing",
            "run_id": run_id,
            "pid": os.getpid(),
            "started_at": started_at,
            "report_path": str(report_file),
            "profile_path": str(profile),
            "recovered_interrupted_run": recovered,
        })
        write_json_private(report_file, {
            "schema": 1,
            "status": "running",
            "selection_kind": "provisional",
            "completed": False,
            "run_id": run_id,
            "reason": "benchmark_in_progress",
            "candidate_results": [],
            "excluded_candidates": [],
        })

        try:
            fixture = locate_fixture()
            cpu_candidate = _portable_cpu_readiness_candidate(worker_paths_list)

            # Prove the packaged portable CPU path before accelerator
            # enumeration, driver probes, or hardware-breaker identity discovery.
            cpu_readiness = {
                "verified": False,
                "status": (
                    "unavailable" if cpu_candidate is None else "unconfigured"
                ),
                "timeout_calibrated": False,
                "calibration_status": "requires_slowest_supported_cpu_measurement",
                "timeout_seconds": None,
                "worker_path": cpu_candidate["worker_path"] if cpu_candidate else None,
                "reason": (
                    "portable_cpu_worker_not_packaged"
                    if cpu_candidate is None
                    else "cpu_readiness_timeout_not_configured"
                ),
            }

            readiness_failure_reported = False
            if cpu_candidate is not None:
                try:
                    readiness_timeout = _configured_cpu_readiness_timeout_seconds()
                except Exception as exc:
                    readiness_timeout = None
                    cpu_readiness.update({
                        "status": "failed",
                        "reason": (
                            "cpu_readiness_timeout_configuration:"
                            + type(exc).__name__
                        ),
                    })

                if readiness_timeout is not None:
                    readiness_started = time.monotonic()
                    readiness_deadline = readiness_started + readiness_timeout
                    latest_safe_deadline = (
                        session_deadline - FIRST_START_NEW_CANDIDATE_RESERVE_SECONDS
                    )
                    if readiness_deadline > latest_safe_deadline:
                        cpu_readiness.update({
                            "status": "failed",
                            "reason": "cpu_readiness_cap_conflicts_with_session_reserve",
                            "timeout_seconds": readiness_timeout,
                        })
                    else:
                        cpu_readiness["timeout_seconds"] = readiness_timeout
                        report_progress({
                            "phase": "cpu-readiness-start",
                            "provider": "cpu",
                            "timeout_seconds": readiness_timeout,
                        })
                        try:
                            readiness_result = run_cpu_readiness(
                                cpu_candidate,
                                {
                                    "model_id": str(model_id),
                                    "architecture": platform.machine().lower(),
                                    "model_sha256": _sha256(model),
                                    "fixture_sha256": _sha256(fixture),
                                    "language": "auto",
                                    "_benchmark_deadline_monotonic": session_deadline,
                                    "_cpu_readiness_deadline_monotonic": readiness_deadline,
                                },
                                model,
                                fixture,
                            )
                            if (
                                not isinstance(readiness_result, dict)
                                or readiness_result.get("verified") is not True
                                or readiness_result.get("transcript_valid") is not True
                            ):
                                raise RuntimeError("cpu_readiness_result_invalid")

                            cpu_readiness.update(readiness_result)
                            cpu_readiness.update({
                                "verified": True,
                                "status": "verified",
                                "timeout_calibrated": False,
                                "calibration_status": (
                                    "requires_slowest_supported_cpu_measurement"
                                ),
                            })
                            report_progress({
                                "phase": "cpu-readiness-complete",
                                "provider": "cpu",
                                "verified": True,
                                "total_ms": cpu_readiness.get("total_ms"),
                            })
                        except Exception as exc:
                            cpu_readiness.update({
                                "verified": False,
                                "status": "failed",
                                "reason": "cpu_readiness_failed:" + type(exc).__name__,
                            })
                            report_progress({
                                "phase": "cpu-readiness-failed",
                                "provider": "cpu",
                                "verified": False,
                                "reason": cpu_readiness["reason"],
                            })
                            readiness_failure_reported = True

                if (
                    cpu_readiness.get("verified") is not True
                    and not readiness_failure_reported
                ):
                    report_progress({
                        "phase": "cpu-readiness-not-verified",
                        "provider": "cpu",
                        "verified": False,
                        "reason": cpu_readiness["reason"],
                    })
            else:
                report_progress({
                    "phase": "cpu-readiness-not-verified",
                    "provider": "cpu",
                    "verified": False,
                    "reason": cpu_readiness["reason"],
                })

            # Start Now is enabled immediately after verified CPU readiness.
            # Honor it before PCI enumeration or any accelerator worker probes.
            start_now_requested = (
                cancel_event is not None
                and cancel_event.reason() == "start-now"
            )
            if start_now_requested:
                discovered_candidates = []
                candidates = []
            else:
                discovered_candidates = discover_hardware_candidates(
                    worker_paths=worker_paths_list,
                    deadline_monotonic=session_deadline,
                )
                candidates = list(discovered_candidates)

            # Preserve the exact discovered portable-CPU row whenever it exists.
            # Its ID and identity fields are part of the runtime fingerprint used
            # later by engine profile revalidation.
            discovered_cpu_candidate = None
            if cpu_candidate is not None and not start_now_requested:
                portable_cpu_path = Path(
                    cpu_candidate["worker_path"]
                ).expanduser().resolve()
                for item in discovered_candidates:
                    if (
                        not isinstance(item, dict)
                        or str(item.get("provider", "")).lower() != "cpu"
                        or not item.get("worker_path")
                    ):
                        continue
                    try:
                        same_portable_cpu = (
                            Path(item["worker_path"]).expanduser().resolve()
                            == portable_cpu_path
                        )
                    except (OSError, RuntimeError, TypeError):
                        same_portable_cpu = False
                    if same_portable_cpu:
                        discovered_cpu_candidate = item
                        break

            if discovered_cpu_candidate is not None:
                cpu_candidate = discovered_cpu_candidate
            elif cpu_candidate is not None:
                # A synthetic readiness candidate is useful for immediate
                # fallback/measurement, but is not machine-discovery evidence.
                cpu_candidate["_first_start_synthetic"] = True

            if cpu_candidate is not None:
                cpu_readiness_verified = (
                    cpu_readiness.get("verified") is True
                )
                cpu_candidate["eligible"] = cpu_readiness_verified
                cpu_candidate["fallback_usable"] = cpu_readiness_verified
                if not cpu_readiness_verified:
                    cpu_candidate["exclusion_reason"] = (
                        "cpu_readiness_not_verified"
                    )
                elif discovered_cpu_candidate is None:
                    candidates.append(cpu_candidate)

            benchmarkable_candidates = (
                _identity_verified_first_start_candidates(candidates)
            )
            gpu_benchmarkable_candidates = _gpu_first_start_candidates(
                benchmarkable_candidates
            )

            report_progress({
                "phase": "hardware-discovered",
                "eligible_count": sum(1 for item in candidates if item.get("eligible", True)),
                "benchmarkable_count": len(gpu_benchmarkable_candidates),
                "discovered_count": len(candidates),
            })

            cpu_worker_path = (
                cpu_candidate.get("worker_path")
                if isinstance(cpu_candidate, dict) else None
            )
            runtime_identity = build_first_start_runtime_identity(
                candidates, cpu_worker_path
            )
            context = {
                "os": "windows" if os.name == "nt" else "linux",
                "architecture": platform.machine().lower(),
                "runtime_fingerprint": runtime_identity["runtime_fingerprint"],
                "worker_build": runtime_identity["worker_build"],
                "model_id": str(model_id),
                "model_sha256": _sha256(model),
                "fixture_sha256": _sha256(fixture),
                "repetitions": 3,
                "language": "auto",
                "decode_config": {"language": "auto", "task": "transcribe"},
            }
            cache_key = _cache_key(context, candidates)
            context["_benchmark_deadline_monotonic"] = session_deadline

            write_json_private(marker, {
                "schema": 1,
                "status": "running",
                "run_id": run_id,
                "pid": os.getpid(),
                "started_at": started_at,
                "report_path": str(report_file),
                "profile_path": str(profile),
                "recovered_interrupted_run": recovered,
                "context": context,
                "cache_key": cache_key,
                "candidate_ids": [
                    str(item.get("candidate_id", "")) for item in candidates
                ],
                "worker_hashes": runtime_identity["worker_hashes"],
                "cpu_readiness": cpu_readiness,
            })

            cpu_only_ready_fallback = (
                not gpu_benchmarkable_candidates
                and cpu_candidate is not None
                and cpu_readiness.get("verified") is True
                and benchmarkable_candidates[0].get("candidate_id")
                    == cpu_candidate.get("candidate_id")
            )
            if cpu_only_ready_fallback:
                cpu_id = str(cpu_candidate["candidate_id"])
                report = {
                    "schema": 1,
                    "status": "cpu-fallback",
                    "selection_kind": "cpu-readiness-fallback",
                    "reason": (
                        "start_now_requested_after_cpu_readiness"
                        if start_now_requested else
                        "no_identity_verified_accelerator_candidates;"
                        " portable_cpu_readiness_verified"
                    ),
                    "benchmark_skipped_by_user": bool(start_now_requested),
                    "eligible_candidate_count": 1,
                    "benchmarkable_candidate_count": 1,
                    "benchmarkable_candidate_ids": [cpu_id],
                    "candidate_results": [],
                    "candidate_order": [cpu_id],
                    "excluded_candidates": [],
                    "selected_candidate_id": cpu_id,
                    "pending_candidate_ids": [],
                }
            elif gpu_benchmarkable_candidates:
                # Only verified GPU providers participate in first-start
                # comparative ranking. CPU is a readiness-checked fallback.
                # One qualified candidate is provisional; two or more qualified
                # candidates can establish a measured median winner.
                report = run_first_start_benchmark(
                    gpu_benchmarkable_candidates,
                    context,
                    lambda candidate, ctx: run_candidate_benchmark(
                        candidate, ctx, model, fixture,
                    ),
                    cache_path=profile,
                    force=recovered,
                    progress_callback=report_progress,
                    prefer_gpu_when_unmeasured=True,
                    cancel_event=cancel_event,
                )
            else:
                report = {
                    "schema": 1,
                    "status": "failed",
                    "selection_kind": "none",
                    "reason": "no_verified_benchmark_candidates_or_cpu_fallback",
                    "eligible_candidate_count": 0,
                    "benchmarkable_candidate_count": 0,
                    "benchmarkable_candidate_ids": [],
                    "candidate_results": [],
                    "candidate_order": [],
                    "excluded_candidates": [],
                    "selected_candidate_id": None,
                    "pending_candidate_ids": [],
                }

            selected_id = report.get("selected_candidate_id")
            selected = next(
                (
                    item for item in candidates
                    if item.get("candidate_id") == selected_id
                ),
                None,
            )
            pending_values = report.get("pending_candidate_ids")
            has_pending_candidates = (
                isinstance(pending_values, list) and bool(pending_values)
            )
            is_incomplete = (
                report.get("status") == "incomplete"
                or (
                    report.get("status") == "failed"
                    and has_pending_candidates
                )
            )
            terminal_unqualified_comparison = (
                report.get("status") == "failed"
                and not has_pending_candidates
                and report.get("reason")
                    != "no_verified_benchmark_candidates_or_cpu_fallback"
            )
            is_not_required = report.get("status") == "not-required"
            shutdown_interrupted = (
                is_incomplete and _first_start_cancel_was_shutdown(cancel_event)
            )
            if (
                selected is None
                and not selected_id
                and cpu_candidate is not None
                and report.get("status") in {"failed", "incomplete"}
                and _cpu_readiness_fallback_allowed(
                    cpu_readiness, has_pending_candidates
                )
            ):
                selected = cpu_candidate
                selected_id = cpu_candidate["candidate_id"]
                report["selected_candidate_id"] = selected_id
                if not is_incomplete:
                    report["status"] = "cpu-fallback"
                report["selection_kind"] = "cpu-readiness-fallback"
                report["reason"] = (
                    "no_comparative_candidate_qualified_using_verified_cpu_readiness"
                )

            report["cpu_readiness"] = cpu_readiness
            if selected is not None:
                selected_digest = selected.get("worker_sha256")
                if (
                    not isinstance(selected_digest, str)
                    or len(selected_digest) != 64
                    or any(
                        character not in "0123456789abcdefABCDEF"
                        for character in selected_digest
                    )
                ):
                    raise RuntimeError(
                        "selected_worker_sha256_missing_or_invalid"
                    )
            if is_incomplete:
                candidate_by_id = {
                    str(item.get("candidate_id", "")): item
                    for item in candidates
                    if isinstance(item, Mapping)
                }
                qualified_ids = {
                    str(item.get("candidate_id", ""))
                    for item in report.get("candidate_results", [])
                    if isinstance(item, Mapping) and item.get("status") == "qualified"
                }
                partial = _first_qualified_priority_candidate(candidate_by_id, qualified_ids, report.get("candidate_order"))
                if partial is None:
                    selected_id_hint = str(report.get("selected_candidate_id") or "")
                    if selected_id_hint in qualified_ids:
                        partial = candidate_by_id.get(selected_id_hint)
                if partial is not None:
                    selected = partial
                    selected_id = str(partial.get("candidate_id") or "")
                    report["selected_candidate_id"] = selected_id
                    report["selection_kind"] = "priority_fallback"
                    report["partial_selection_reason"] = (
                        "First individually qualified candidate in hardware priority "
                        "order; the comparison is incomplete and no overall speed "
                        "winner has been established."
                    )

            report["selected_runtime"] = (
                {
                    key: selected.get(key)
                    for key in (
                        "candidate_id", "provider", "identity_kind",
                        "identity_value", "worker_path", "worker_sha256",
                        "worker_variant", "worker_version", "driver",
                        "driver_version", "runtime_version",
                        "runtime_selector", "runtime_selector_kind", "device",
                        "device_type", "dxgi_adapter_luid",
                    )
                }
                if selected is not None else None
            )
            profile_data = (
                {
                    "schema": 1,
                    "completed": True,
                    "selection_kind": str(report.get("selection_kind") or ""),
                    "model_id": str(context["model_id"]),
                    "model_sha256": str(context["model_sha256"]),
                    "os": str(context["os"]),
                    "architecture": str(context["architecture"]),
                    "runtime_fingerprint": str(context["runtime_fingerprint"]),
                    "worker_build": str(context["worker_build"]),
                    "fixture_sha256": str(context["fixture_sha256"]),
                    "selected_runtime": report["selected_runtime"],
                }
                if (
                    selected is not None
                    and not selected.get("_first_start_synthetic", False)
                    and not start_now_requested
                ) else None
            )
            report["engine_profile"] = (
                profile_data
                if profile_data is not None and not is_incomplete and not is_not_required
                else None
            )
            report["partial_engine_profile"] = (
                profile_data
                if profile_data is not None and is_incomplete and not is_not_required
                else None
            )
            report.update({
                "run_id": run_id,
                "completed": not is_incomplete and not is_not_required,
                "recovered_interrupted_run": recovered,
                "unqualified_comparison": terminal_unqualified_comparison,
                "retry_state": _load_interrupted_attempt_state(attempt_state_path),
            })
            if is_incomplete or is_not_required:
                report["completion_schema"] = None
                report["pending_candidate_ids"] = list(
                    report.get("pending_candidate_ids", [])
                )
            else:
                report["completion_schema"] = 1
                report["completed_at"] = _utc_now()
            write_json_private(report_file, report)
            if not is_incomplete and not is_not_required:
                try:
                    _persist_last_successful_engine_profile(report_file, report)
                except OSError as exc:
                    print(
                        "[RDT Connect] Could not update last-successful selection; "
                        f"the previous one is preserved ({type(exc).__name__})."
                    )
            report_progress({
                "phase": (
                    "benchmark-not-required"
                    if report.get("status") == "not-required"
                    else ("incomplete" if is_incomplete else "complete")
                ),
                "status": report.get("status"),
                "selection_kind": report.get("selection_kind"),
                "selected_candidate_id": report.get("selected_candidate_id"),
                "pending_count": len(report.get("pending_candidate_ids", [])),
                "reason": report.get("reason"),
                "cpu_readiness_verified": bool(cpu_readiness.get("verified")),
            })
            if is_incomplete:
                if shutdown_interrupted:
                    try:
                        attempt_state = _finalize_shutdown_interruption(
                            attempt_state_path,
                            report_file,
                            marker,
                            report,
                            run_id,
                        )
                        print(
                            "[RDT Connect] App shutdown interruption was durably "
                            "recorded; completed candidate results and the scheduler "
                            f"checkpoint were preserved ({attempt_state})."
                        )
                    except OSError as state_error:
                        # Leave the running marker as a recovery witness. The next
                        # application process will account for this run idempotently.
                        print(
                            "[RDT Connect] Could not persist the app-shutdown "
                            "interruption; preserving its running marker "
                            f"({type(state_error).__name__})."
                        )
                else:
                    checkpoint_marker = _load_json_object(marker) or {}
                    checkpoint_marker.update({
                        "schema": 1,
                        "status": "checkpointed",
                        "run_id": run_id,
                        "checkpointed_at": _utc_now(),
                        "reason": str(
                            report.get("reason") or report.get("status") or "incomplete"
                        ),
                        "pending_candidate_ids": list(
                            report.get("pending_candidate_ids", [])
                        ),
                    })
                    write_json_private(marker, checkpoint_marker)
            elif terminal_unqualified_comparison:
                try:
                    attempt_state = _record_unqualified_comparison(
                        attempt_state_path, run_id
                    )
                    report["retry_state"] = attempt_state
                    write_json_private(report_file, report)
                    _remove_run_marker(marker)
                except OSError as state_error:
                    # Keep the running marker as a recovery witness. The completed
                    # report carries an idempotent unqualified-comparison flag.
                    print(
                        "[RDT Connect] Could not persist the completed comparison "
                        f"failure count ({type(state_error).__name__}); preserving its marker."
                    )
            else:
                if not is_not_required:
                    try:
                        attempt_state = _clear_interrupted_attempts(attempt_state_path)
                        report["retry_state"] = attempt_state
                        write_json_private(report_file, report)
                    except OSError as state_error:
                        print(
                            "[RDT Connect] Could not reset the first-start retry streak "
                            f"({type(state_error).__name__})."
                        )
                _remove_run_marker(marker)
            return report

        except Exception as exc:
            failure = provisional_report(
                "benchmark_orchestration_error:" + type(exc).__name__
            )
            failure.update({
                "status": "failed",
                "selection_kind": "none",
                "run_id": run_id,
                "completed": False,
                "completion_schema": None,
                "completed_at": _utc_now(),
                "recovered_interrupted_run": recovered,
            })
            write_json_private(report_file, failure)
            try:
                attempt_state = _record_interrupted_attempt(
                    attempt_state_path, run_id
                )
                failure["retry_state"] = attempt_state
                write_json_private(report_file, failure)
                _remove_run_marker(marker)
            except OSError as state_error:
                # Preserve the marker so the next launch can recover this run.
                # The run ID makes recovery accounting idempotent.
                print(
                    "[RDT Connect] Could not persist the failed first-start "
                    f"attempt ({type(state_error).__name__}); preserving its marker."
                )
            report_progress({
                "phase": "failed",
                "status": "failed",
                "selection_kind": "none",
                "completed": False,
                "reason": failure["reason"],
            })
            return failure
