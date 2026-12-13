from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core.telemetry import (
    ResourceTelemetry,
    TaskTelemetrySession,
    TelemetryRecorder,
    get_runtime_telemetry_recorder,
)
from core.resource_manager import ResourceManager, ModelResourceProfile, AdmissionRequest
from core.events import EventBus
from core.runtime import RuntimeManager, ServiceSpec
from benchmarks.resource_benchmark import run_benchmark


class _FakeProcess:
    def __init__(self, pid, parent=0, children=()):
        self.pid = pid
        self._parent = parent
        self._children = list(children)
        self._cpu_calls = 0

    def children(self, recursive=False):
        return self._children

    def ppid(self):
        return self._parent

    def memory_info(self):
        return SimpleNamespace(rss=1000 * self.pid, private=700 * self.pid)

    def memory_full_info(self):
        raise AssertionError("private bytes is available on the fake platform")

    def cpu_times(self):
        return SimpleNamespace(user=1.25 * self.pid, system=0.25 * self.pid)

    def cpu_percent(self, interval=None):
        self._cpu_calls += 1
        return 0.0 if self._cpu_calls == 1 else 24.0

    def num_threads(self):
        return self.pid + 1


class ResourceTelemetryTests(unittest.TestCase):
    def test_process_tree_metrics_and_cpu_priming_are_explicit(self):
        child = _FakeProcess(22, parent=11)
        root = _FakeProcess(11, children=[child])
        memory = SimpleNamespace(total=16000, available=6000, percent=62.5)
        pagefile = SimpleNamespace(used=500, total=1500, percent=33.3)
        pdh = SimpleNamespace(sample=lambda: {
            "commit_charge_bytes": 12000, "commit_limit_bytes": 24000,
            "pages_per_second": 4.5, "page_reads_per_second": 1.0,
        })
        with patch("core.telemetry.psutil.virtual_memory", return_value=memory), \
             patch("core.telemetry.psutil.swap_memory", return_value=pagefile), \
             patch("core.telemetry.psutil.cpu_count", return_value=12), \
             patch("core.telemetry.psutil.cpu_percent", side_effect=[0.0, 38.0]), \
             patch("core.telemetry.psutil.Process", return_value=root):
            telemetry = ResourceTelemetry(11, pdh=pdh)
            first = telemetry.sample()
            second = telemetry.sample()
        self.assertIsNone(first["system"]["total_cpu_percent"])
        self.assertEqual(second["system"]["total_cpu_percent"], 38.0)
        self.assertIsNone(first["sampling_interval_seconds"])
        self.assertGreaterEqual(second["sampling_interval_seconds"], 0)
        self.assertTrue(second["timestamp_utc"].endswith("+00:00"))
        self.assertEqual(second["system"]["commit_charge_bytes"], 12000)
        self.assertEqual(second["system"]["commit_percent"], 50.0)
        self.assertEqual(second["system"]["pages_per_second"], 4.5)
        self.assertEqual(second["jarvis"]["process_count"], 2)
        self.assertEqual(second["jarvis"]["working_set_bytes"], 33000)
        self.assertEqual(second["jarvis"]["private_bytes"], 23100)
        self.assertEqual(second["jarvis"]["thread_count"], 35)
        self.assertEqual(second["jarvis"]["cpu_percent_one_core_sum"], 48.0)
        self.assertIsNone(first["jarvis"]["processes"][0]["cpu_percent_one_core"])
        self.assertEqual(second["jarvis"]["processes"][0]["cpu_time_user_seconds"], 13.75)
        self.assertEqual(second["jarvis"]["processes"][1]["parent_pid"], 11)
        self.assertEqual(second["jarvis"]["processes"][0]["ownership_classification"], "jarvis_root")
        self.assertEqual(second["jarvis"]["processes"][1]["ownership_classification"], "descendant_unclassified")

    def test_sampler_adds_no_worker_threads_and_health_failure_is_isolated(self):
        import threading
        before = {thread.ident for thread in threading.enumerate()}
        failed_runtime = SimpleNamespace(snapshot=lambda: (_ for _ in ()).throw(RuntimeError("ignored")))
        with patch("core.telemetry.psutil.virtual_memory", return_value=SimpleNamespace(total=1, available=1, percent=0)), \
             patch("core.telemetry.psutil.cpu_count", return_value=1), \
             patch("core.telemetry.psutil.cpu_percent", return_value=1):
            telemetry = ResourceTelemetry(runtime_manager=failed_runtime,
                                          pdh=SimpleNamespace(sample=lambda: {}))
            record = telemetry.sample()
        after = {thread.ident for thread in threading.enumerate()}
        self.assertIsNone(record["runtime"])
        self.assertEqual(after, before)

    def test_optional_health_is_allow_listed_and_no_content_is_retained(self):
        runtime = {"state": "RUNNING", "last_exception": "PRIVATE TEXT", "services": {
            "vision": {"state": "RUNNING", "last_exception": "screenshot content", "service_health": {
                "worker_count": 1, "queue_depth": 2, "prompt": "secret"}}}}
        event_bus = {"queue_depth": 3, "rejected": 1, "payload": "private"}
        with patch("core.telemetry.psutil.virtual_memory", return_value=SimpleNamespace(total=1, available=1, percent=0)), \
             patch("core.telemetry.psutil.swap_memory", return_value=SimpleNamespace(used=0,total=0,percent=0)), \
             patch("core.telemetry.psutil.cpu_count", return_value=1), \
             patch("core.telemetry.psutil.cpu_percent", return_value=1):
            record = ResourceTelemetry(runtime_manager=SimpleNamespace(snapshot=lambda: runtime),
                                        event_bus=SimpleNamespace(health=lambda: event_bus),
                                        retention_metrics={"frames": 1, "raw_audio": "do not record"},
                                        model_residency={"moondream:latest": False, "api_key": True},
                                        pdh=SimpleNamespace(sample=lambda: {})).sample()
        encoded = json.dumps(record)
        self.assertNotIn("PRIVATE TEXT", encoded)
        self.assertNotIn("screenshot content", encoded)
        self.assertNotIn("secret", encoded)
        self.assertEqual(record["runtime"]["services"]["vision"]["metrics"],
                         {"worker_count": 1, "queue_depth": 2})
        self.assertEqual(record["resource_retention"], {
            "metrics": {"frames": 1}, "model_loaded": {"moondream:latest": False},
        })

    def test_task_recorder_filters_payload_and_keeps_safe_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "telemetry.jsonl"
            recorder = TelemetryRecorder(path, run_id="run-test")
            recorder.record_task("task-1", "vision", priority="interactive", execution_route="ollama",
                                 inference_seconds=1.4, prompt="personal content", image="pixels")
            recorder.close()
            row = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(row["run_id"], "run-test")
        self.assertEqual(row["task_id"], "task-1")
        self.assertEqual(row["inference_seconds"], 1.4)
        self.assertNotIn("prompt", row)
        self.assertNotIn("image", row)

    def test_execution_session_correlates_untracked_attempt_and_safe_steps(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "execution.jsonl"
            recorder = TelemetryRecorder(path, run_id="run-test")
            session = TaskTelemetrySession(
                recorder,
                execution_id="exec-123",
                task_id=None,
                workload_type="agent_task",
                tracking_status="UNTRACKED",
            )
            outcome = SimpleNamespace(
                status=SimpleNamespace(value="PARTIAL"),
                failure_code="step_execution_failed",
                summary="PRIVATE GOAL OR RESULT MUST NOT APPEAR",
                steps=(SimpleNamespace(
                    step_id="step_1",
                    operation="web_search",
                    status=SimpleNamespace(value="FAILED"),
                    attempts=2,
                    verification_passed=False,
                    duration_seconds=0.75,
                    failure_code="not_verified",
                    result="PRIVATE TOOL RESULT MUST NOT APPEAR",
                ),),
            )
            session.finish(outcome, tracking_status="UNTRACKED")
            recorder.close()
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

        self.assertEqual([row["record_type"] for row in rows], ["execution", "execution_step", "execution"])
        self.assertTrue(all(row["schema_version"] == 3 for row in rows))
        self.assertTrue(all(row["execution_id"] == "exec-123" for row in rows))
        self.assertTrue(all("task_id" not in row for row in rows))
        self.assertEqual(rows[0]["event"], "started")
        self.assertEqual(rows[1]["operation"], "web_search")
        self.assertEqual(rows[1]["duration_seconds"], 0.75)
        self.assertEqual(rows[-1]["status"], "PARTIAL")
        encoded = json.dumps(rows)
        self.assertNotIn("PRIVATE GOAL", encoded)
        self.assertNotIn("PRIVATE TOOL RESULT", encoded)

    def test_runtime_task_telemetry_requires_explicit_output_path(self):
        import os
        with patch.dict(os.environ, {"JARVIS_TELEMETRY_PATH": ""}):
            self.assertIsNone(get_runtime_telemetry_recorder())
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ,
            {"JARVIS_TELEMETRY_PATH": str(Path(directory) / "runtime.jsonl")},
        ):
            recorder = get_runtime_telemetry_recorder()
            self.assertIsInstance(recorder, TelemetryRecorder)
            recorder.record_execution(
                "exec-456", "agent_task", event="started", tracking_status="TRACKED",
                status="RUNNING", task_id="task-456",
            )
            self.assertTrue(Path(directory, "runtime.jsonl").exists())

    def test_task_telemetry_accepts_non_durable_tracking_states(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "tracking.jsonl"
            recorder = TelemetryRecorder(output, run_id="tracking-statuses")
            for index, status in enumerate(("IN_MEMORY_ONLY", "PERSISTENCE_UNCERTAIN"), 1):
                recorder.record_execution(
                    f"exec-{index}", "agent_task", event="started", tracking_status=status,
                    status="RUNNING", task_id=f"task-{index}",
                )
            rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([row["tracking_status"] for row in rows], [
            "IN_MEMORY_ONLY", "PERSISTENCE_UNCERTAIN",
        ])

    def test_benchmark_is_opt_in_and_records_scenario_samples(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "run.jsonl"
            with patch("benchmarks.resource_benchmark.ResourceTelemetry") as sampler:
                sampler.return_value.sample.return_value = {"record_type": "resource_sample", "system": {}}
                result = run_benchmark("jarvis_stopped", duration_s=0.01, interval_s=0.25,
                                       jarvis_pid=None, output=output)
            rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(result["status"], "completed")
        self.assertGreaterEqual(result["sample_count"], 1)
        self.assertEqual(rows[0]["record_type"], "benchmark_run")
        self.assertTrue(any(row.get("record_type") == "resource_sample" for row in rows))
        self.assertEqual(rows[-1]["record_type"], "benchmark_end")

    def test_running_scenario_requires_explicit_pid(self):
        with self.assertRaisesRegex(ValueError, "--pid is required"):
            run_benchmark("jarvis_idle", duration_s=1, interval_s=1, jarvis_pid=None, output="unused.jsonl")

    def test_runtime_snapshot_includes_lifecycle_fields_but_filters_free_text(self):
        runtime = {"state": "FAILED", "shutdown_complete": False,
                   "last_exception": "private terminal output", "startup_order": ["event_bus"],
                   "startup_errors": {"vision": "private error"},
                   "shutdown_failures": ["vision"], "shutdown_blocked": {"event_bus": ["vision"]},
                   "services": {"vision": {"state": "BLOCKED", "dependencies": ["event_bus"],
                       "blocked_by": ["event_bus"], "blocked_reason": "personal data",
                       "start_timed_out": True, "restart_count": 2,
                       "last_exception_type": "TimeoutError", "service_health": {"active_workers": 1}}}}
        safe = ResourceTelemetry._health_snapshot(runtime)
        self.assertEqual(safe["state"], "FAILED")
        self.assertEqual(safe["services"]["vision"]["blocked_by"], ["event_bus"])
        self.assertEqual(safe["services"]["vision"]["metrics"], {"active_workers": 1})
        self.assertEqual(safe["blocked_service_count"], 1)
        self.assertEqual(safe["startup_error_count"], 1)
        self.assertNotIn("blocked_reason", json.dumps(safe))
        self.assertNotIn("private terminal output", json.dumps(safe))

    def test_resource_manager_snapshot_is_read_only_and_redacts_task_id(self):
        manager = ResourceManager()
        manager.register_model_profile(ModelResourceProfile("vision", "model-x", 1, 1, "measured"))
        with patch.object(manager, "sample", side_effect=AssertionError("must not sample")):
            raw = manager.telemetry_snapshot()
        self.assertEqual(raw["pressure_state"], "normal")
        self.assertEqual(raw["profiles"][0]["characterized"], True)
        manager._last_admission = {"admitted": False, "workload": "vision", "model_id": "model-x",
                                   "profile_characterized": True,
                                   "reason": "busy with another active heavy workload; task secret-123"}
        safe = ResourceTelemetry._optional_resource_snapshot(manager)
        encoded = json.dumps(safe)
        self.assertNotIn("secret-123", encoded)
        self.assertEqual(safe["active_lease_count"], 0)

    def test_sample_integrates_resource_manager_with_live_os_headroom(self):
        manager = ResourceManager()
        memory = SimpleNamespace(total=1000, available=0, percent=100.0)
        pdh = SimpleNamespace(sample=lambda: {"commit_charge_bytes": 0, "commit_limit_bytes": 0,
                                              "pages_per_second": None, "page_reads_per_second": None})
        with patch("core.telemetry.psutil.virtual_memory", return_value=memory), \
             patch("core.telemetry.psutil.cpu_count", return_value=1), \
             patch("core.telemetry.psutil.cpu_percent", return_value=0), \
             patch.object(manager, "sample", side_effect=AssertionError("telemetry must not sample the manager")):
            sample = ResourceTelemetry(resource_manager=manager, pdh=pdh).sample()
        self.assertEqual(sample["resource_manager"]["pressure_state"], "normal")
        self.assertEqual(sample["resource_manager"]["system_headroom"]["physical_ram_available_bytes"], 0)
        self.assertEqual(sample["resource_manager"]["system_headroom"]["commit_headroom_bytes"], 0)
        self.assertIsNone(sample["system"]["pages_per_second"])

    def test_sample_integrates_live_runtime_manager_and_event_bus_apis(self):
        class InertService:
            running = False
            def start(self, _stop_event): self.running = True
            def request_stop(self): self.running = False
            def join(self, _timeout): return True
            def health(self): return {"worker_count": 0}

        bus = EventBus()
        runtime = RuntimeManager()
        runtime.register(ServiceSpec("probe", InertService()))
        runtime.start_all()
        bus.start()
        try:
            with patch("core.telemetry.psutil.virtual_memory", return_value=SimpleNamespace(total=1, available=0, percent=100)), \
                 patch("core.telemetry.psutil.cpu_count", return_value=1), \
                 patch("core.telemetry.psutil.cpu_percent", return_value=0):
                row = ResourceTelemetry(runtime_manager=runtime, event_bus=bus,
                                        resource_manager=ResourceManager(),
                                        pdh=SimpleNamespace(sample=lambda: {})).sample()
            self.assertEqual(row["runtime"]["state"], "RUNNING")
            self.assertEqual(row["runtime"]["services"]["probe"]["state"], "RUNNING")
            self.assertTrue(row["event_bus"]["started"])
            self.assertEqual(row["event_bus"]["queue_capacity"], 128)
            self.assertEqual(row["resource_manager"]["pressure_state"], "normal")
        finally:
            runtime.stop_all()
            bus.stop()

    def test_event_bus_duration_metrics_and_optional_resource_node(self):
        event = {"queue_depth": 1, "queue_capacity": 4, "accepted": 3, "rejected": 1,
                 "completed": 2, "handler_errors": 1, "queue_wait_total_s": 0.5,
                 "queue_wait_max_s": 0.4, "handler_duration_total_s": 1.25,
                 "handler_duration_max_s": 1.0, "max_queue_depth": 3}
        safe = ResourceTelemetry._health_snapshot(event)
        self.assertEqual(safe["handler_duration_max_s"], 1.0)
        self.assertEqual(safe["queue_wait_total_s"], 0.5)
        self.assertIsNone(ResourceTelemetry._optional_resource_snapshot(None))

    def test_schema_accepts_v1_and_v2_records(self):
        schema = json.loads(Path("benchmarks/resource_telemetry.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")
        self.assertEqual(schema["properties"]["schema_version"]["enum"], [1, 2, 3])
        accepted = schema["properties"]["record_type"]["enum"]
        for version in (1, 2, 3):
            record = {"schema_version": version, "record_type": "resource_sample"}
            self.assertIn(record["record_type"], accepted)
            self.assertIn(record["schema_version"], schema["properties"]["schema_version"]["enum"])
        self.assertIn("execution", accepted)
        self.assertIn("execution_step", accepted)
        tracking = schema["properties"]["tracking_status"]["enum"]
        self.assertIn("IN_MEMORY_ONLY", tracking)
        self.assertIn("PERSISTENCE_UNCERTAIN", tracking)

    def test_benchmark_run_metadata_is_safe_and_versioned(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "run.jsonl"
            with patch("benchmarks.resource_benchmark.ResourceTelemetry") as sampler:
                sampler.return_value.sample.return_value = {"record_type": "resource_sample"}
                run_benchmark("jarvis_stopped", duration_s=0.01, interval_s=0.25,
                              jarvis_pid=None, output=output, workload_label="stopped_probe")
            run = json.loads(output.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(run["workload_label"], "stopped_probe")
        self.assertIn("git_revision", run)
        self.assertEqual(run["schema_version"], 2)


if __name__ == "__main__":
    unittest.main()

