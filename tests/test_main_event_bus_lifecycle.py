import unittest


class FakeRuntime:
    def __init__(self, *, fail=False):
        self.stopped = 0
        self.fail = fail

    def stop_all(self):
        self.stopped += 1
        if self.fail:
            raise RuntimeError("stop failure")
        return {"state": "STOPPED", "services": {}}


class FakeIsland:
    def __init__(self, runtime, *, fail=False):
        self._runtime_manager = runtime
        self.fail = fail

    def run(self):
        if self.fail:
            raise RuntimeError("Qt loop failure")


class MainEventBusLifecycleTests(unittest.TestCase):
    def test_normal_qt_exit_stops_runtime(self):
        from main import _run_qt_lifecycle
        runtime = FakeRuntime()
        island = FakeIsland(runtime)
        _run_qt_lifecycle(island)
        self.assertEqual(runtime.stopped, 1)

    def test_exceptional_qt_exit_stops_runtime(self):
        from main import _run_qt_lifecycle
        runtime = FakeRuntime()
        island = FakeIsland(runtime, fail=True)
        with self.assertRaisesRegex(RuntimeError, "Qt loop failure"):
            _run_qt_lifecycle(island)
        self.assertEqual(runtime.stopped, 1)

    def test_nonzero_qt_exit_stops_runtime_and_returns_status(self):
        from main import _run_qt_lifecycle

        class NonzeroIsland(FakeIsland):
            def run(self):
                return 7

        runtime = FakeRuntime()
        self.assertEqual(_run_qt_lifecycle(NonzeroIsland(runtime)), 7)
        self.assertEqual(runtime.stopped, 1)

    def test_repeated_shutdown_only_calls_runtime_once(self):
        from main import _stop_runtime
        runtime = FakeRuntime()
        island = FakeIsland(runtime)
        self.assertEqual(_stop_runtime(island)["state"], "STOPPED")
        self.assertEqual(_stop_runtime(island)["state"], "STOPPED")
        self.assertEqual(runtime.stopped, 1)

    def test_incomplete_shutdown_is_reported_and_a_later_cleanup_can_finish(self):
        from main import _stop_runtime

        class DelayedRuntime(FakeRuntime):
            def stop_all(self):
                self.stopped += 1
                if self.stopped == 1:
                    return {"state": "FAILED", "shutdown_complete": False,
                            "shutdown_failures": ["consumer"], "shutdown_blocked": {"event_bus": ["consumer"]}}
                return {"state": "STOPPED", "shutdown_complete": True}

        runtime = DelayedRuntime()
        island = FakeIsland(runtime)
        with self.assertLogs("jarvis", "ERROR") as alerts:
            _stop_runtime(island)
        self.assertIn("consumer", alerts.output[0])
        self.assertIn("event_bus", alerts.output[0])
        self.assertFalse(island._runtime_shutdown_complete)
        _stop_runtime(island)
        self.assertTrue(island._runtime_shutdown_complete)
        _stop_runtime(island)
        self.assertEqual(runtime.stopped, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
