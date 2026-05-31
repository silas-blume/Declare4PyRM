"""Z3 edge cases and robustness tests.

Tests single-event traces, self-loops, unmatched activities, large traces,
vacuity semantics, RUM preprocessing, combined constraints, and error paths.
"""

from __future__ import annotations

import unittest

from Declare4Py.ProcessMiningTasks.Monitoring.MPDeclareRuntimeMonitor import MPDeclareRuntimeMonitor
from Declare4Py.ProcessMiningTasks.Monitoring.Z3RuntimeBackend import Z3RuntimeBackend
from Declare4Py.Utils.Declare.TraceStates import TraceState

from tests.unit_tests.z3_monitoring.helpers import build_d4py_log, build_model, make_event, z3_evaluate


class TestZ3EdgeCases(unittest.TestCase):
    """Edge cases: single-event traces, self-loops, unmatched activities,
    large traces, vacuity, RUM preprocessing."""

    def test_single_event_trace_unary(self):
        """Single event against all unary templates."""
        model = build_model("\n".join([
            "activity A",
            "Existence[A] | |",
            "Absence2[A] | |",
            "Exactly1[A] | |",
            "Init[A] | |",
            "End[A] | |",
        ]))
        results = z3_evaluate(model, ["A"], completed=True)

        self.assertEqual(results[0].state, TraceState.SATISFIED)   # Existence1
        self.assertEqual(results[1].state, TraceState.SATISFIED)   # Absence2 (only 1 A, threshold 2)
        self.assertEqual(results[2].state, TraceState.SATISFIED)   # Exactly1
        self.assertEqual(results[3].state, TraceState.SATISFIED)   # Init
        self.assertEqual(results[4].state, TraceState.SATISFIED)   # End

    def test_self_loop_response(self):
        """Response[A, A]: each A both activates and fulfills pending activations.

        In the Z3 backend, when processing events sequentially, the second A
        fulfills the first A's pending activation. The second A also activates,
        but it simultaneously fulfills itself (since the loop allows the same
        event to be both activation target and fulfiller). Result: SATISFIED."""
        model = build_model("activity A\nResponse[A, A] | | |")
        result_two = z3_evaluate(model, ["A", "A"], completed=True)[0]
        self.assertEqual(result_two.state, TraceState.SATISFIED)

    def test_self_loop_response_prefix(self):
        """Response[A, A] prefix: A, A — all activations fulfilled → POSSIBLY_SATISFIED."""
        model = build_model("activity A\nResponse[A, A] | | |")
        result = z3_evaluate(model, ["A", "A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_no_matching_activities_binary(self):
        """Trace has no events matching any constraint activity."""
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "activity C",
            "Response[A, B] | | |",
            "Precedence[A, B] | | |",
        ]))
        results = z3_evaluate(model, ["C", "C", "C"], completed=True)
        # No activation → vacuity=False → VIOLATED (vacuity zero state)
        for r in results:
            self.assertEqual(r.state, TraceState.VIOLATED)

    def test_no_matching_activities_binary_prefix(self):
        model = build_model("activity A\nactivity B\nactivity C\nResponse[A, B] | | |")
        result = z3_evaluate(model, ["C"], completed=False)[0]
        # No activation + not completed → POSSIBLY_VIOLATED
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    def test_large_trace(self):
        """Ensure 200-event trace doesn't crash and produces correct final state."""
        model = build_model("activity A\nactivity B\nResponse[A, B] | | |")
        # Pattern: A, B repeated 100 times
        trace = []
        for _ in range(100):
            trace.extend(["A", "B"])
        result = z3_evaluate(model, trace, completed=True)[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_large_trace_unfulfilled(self):
        """200 events ending with unfulfilled activation."""
        model = build_model("activity A\nactivity B\nResponse[A, B] | | |")
        trace = []
        for _ in range(99):
            trace.extend(["A", "B"])
        trace.append("A")  # Final unfulfilled activation
        result = z3_evaluate(model, trace, completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_vacuity_true_vs_false(self):
        """With vacuity=True, no activation → SATISFIED; with vacuity=False → VIOLATED."""
        model = build_model("activity A\nactivity B\nactivity C\nResponse[A, B] | | |")
        trace = [make_event("C", 0)]

        backend_vac = Z3RuntimeBackend(consider_vacuity=True)
        result_vac = backend_vac.evaluate_trace(trace, model, "concept:name", True)[0]

        backend_novac = Z3RuntimeBackend(consider_vacuity=False)
        result_novac = backend_novac.evaluate_trace(trace, model, "concept:name", True)[0]

        self.assertEqual(result_vac.state, TraceState.SATISFIED)
        self.assertEqual(result_novac.state, TraceState.VIOLATED)

    def test_vacuity_true_prefix(self):
        """With vacuity=True and no activation on prefix → POSSIBLY_SATISFIED."""
        model = build_model("activity A\nactivity B\nactivity C\nResponse[A, B] | | |")
        trace = [make_event("C", 0)]

        backend_vac = Z3RuntimeBackend(consider_vacuity=True)
        result = backend_vac.evaluate_trace(trace, model, "concept:name", False)[0]

        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_rum_preprocessing_with_z3_backend(self):
        """Not Succession → Not Response via RUM preprocessing, then Z3 evaluates correctly."""
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Not Succession[A, B] | | |",
        ]))

        monitor = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="z3", rum_preprocessing=True,
        )
        # A then B → the normalized Not Response[A, B] should be violated
        monitor.process_event("t", make_event("A", 0))
        monitor.process_event("t", make_event("B", 1))
        final = monitor.finalize_trace("t")

        # The display key is the original constraint string
        key = "Not Succession[A, B] | | |"
        self.assertEqual(final[key].state, TraceState.VIOLATED)

    def test_rum_preprocessing_conflict_uses_original_strings(self):
        """Conflict explanations after RUM preprocessing should reference
        original constraint strings, not the normalized ones."""
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Succession[A, B] | | |",
        ]))

        monitor = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="z3", rum_preprocessing=True,
        )
        monitor.process_event("t", make_event("A", 0))

        explanations = monitor.get_last_conflict_explanations("t")
        resp_expl = explanations["Response[A, B] | | |"]
        self.assertIsNotNone(resp_expl)
        assert resp_expl is not None
        self.assertIn("Not Succession[A, B] | | |", resp_expl["contradicting_constraints"])

    def test_init_end_combined(self):
        """Init[A] + End[B] on traces with various patterns."""
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Init[A] | |",
            "End[B] | |",
        ]))

        # [A, B] → both satisfied
        r1 = z3_evaluate(model, ["A", "B"])
        self.assertEqual(r1[0].state, TraceState.SATISFIED)
        self.assertEqual(r1[1].state, TraceState.SATISFIED)

        # [B, A] → both violated
        r2 = z3_evaluate(model, ["B", "A"])
        self.assertEqual(r2[0].state, TraceState.VIOLATED)
        self.assertEqual(r2[1].state, TraceState.VIOLATED)

        # [A] → Init satisfied, End violated
        r3 = z3_evaluate(model, ["A"])
        self.assertEqual(r3[0].state, TraceState.SATISFIED)
        self.assertEqual(r3[1].state, TraceState.VIOLATED)

    def test_chain_response_and_chain_precedence_combined(self):
        """Chain Response[A, B] + Chain Precedence[A, B]: both require A immediately before B."""
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Chain Response[A, B] | | |",
            "Chain Precedence[A, B] | | |",
        ]))

        # [A, B] → both satisfied
        r1 = z3_evaluate(model, ["A", "B"])
        self.assertEqual(r1[0].state, TraceState.SATISFIED)
        self.assertEqual(r1[1].state, TraceState.SATISFIED)

        # [A, C, B] → Chain Response violated, Chain Precedence violated
        r2 = z3_evaluate(model, ["A", "C", "B"])
        self.assertEqual(r2[0].state, TraceState.VIOLATED)
        self.assertEqual(r2[1].state, TraceState.VIOLATED)

    def test_multiple_constraints_same_template(self):
        """Multiple Response constraints on different activity pairs."""
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "activity C",
            "Response[A, B] | | |",
            "Response[A, C] | | |",
        ]))

        # [A, B] → first satisfied, second violated (no C)
        r = z3_evaluate(model, ["A", "B"])
        self.assertEqual(r[0].state, TraceState.SATISFIED)
        self.assertEqual(r[1].state, TraceState.VIOLATED)

    def test_z3_backend_missing_z3_raises(self):
        """If z3-solver is not installed, constructing the backend should raise."""
        try:
            import z3  # noqa: F401
            self.skipTest("z3-solver is installed; cannot test missing-z3 guard")
        except ImportError:
            with self.assertRaises(RuntimeError):
                Z3RuntimeBackend()

    def test_unsupported_backend_raises(self):
        """Unknown backend string should raise RuntimeError."""
        model = build_model("activity A\nExistence[A] | |")
        with self.assertRaises(RuntimeError):
            MPDeclareRuntimeMonitor(model, backend="unknown")

    def test_finalize_unknown_trace_raises(self):
        model = build_model("activity A\nExistence[A] | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        with self.assertRaises(RuntimeError):
            monitor.finalize_trace("nonexistent")

    def test_process_event_after_finalize_raises(self):
        model = build_model("activity A\nExistence[A] | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", make_event("A", 0))
        monitor.finalize_trace("t")
        with self.assertRaises(RuntimeError):
            monitor.process_event("t", make_event("A", 1))

    def test_results_browser_out_of_bounds_raises(self):
        model = build_model("activity A\nExistence[A] | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", make_event("A", 0))
        browser = monitor.get_results_browser()
        with self.assertRaises(RuntimeError):
            browser.get_event_conflict_explanations("t", 5)

    def test_get_metric_frame_returns_dataframe(self):
        """The results browser can produce a pandas DataFrame."""
        model = build_model("activity A\nactivity B\nResponse[A, B] | | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        browser = monitor.run(build_d4py_log([["A", "B"]]))
        df = browser.get_metric_frame("case_0", "state")
        self.assertGreater(len(df), 0)

    def test_z3_count_true_correctness(self):
        """Directly verify the Z3 _count_true helper."""
        backend = Z3RuntimeBackend(consider_vacuity=False)
        self.assertEqual(backend._count_true([True, False, True, True]), 3)
        self.assertEqual(backend._count_true([False, False]), 0)
        self.assertEqual(backend._count_true([]), 0)
        self.assertEqual(backend._count_true([True]), 1)


if __name__ == "__main__":
    unittest.main()
