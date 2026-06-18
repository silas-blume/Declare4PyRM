"""Z3 streaming-mode tests.

Tests event-by-event state evolution, trace independence, finalize
semantics, timeline consistency, and replay vs streaming equivalence.
"""

from __future__ import annotations

import unittest

from Declare4Py.ProcessMiningTasks.Monitoring.MPDeclareRuntimeMonitor import MPDeclareRuntimeMonitor
from Declare4Py.ProcessMiningTasks.Monitoring.Z3RuntimeBackend import Z3RuntimeBackend
from Declare4Py.Utils.Declare.TraceStates import TraceState

from tests.unit_tests.z3_monitoring.helpers import build_d4py_log, build_model, make_event


class TestZ3StreamingBehavior(unittest.TestCase):
    """Streaming-mode tests: event-by-event state evolution, trace
    independence, finalize semantics, and timeline consistency."""

    def test_state_evolution_response(self):
        """Track state evolution of Response[A, B] through streaming events."""
        model = build_model("activity A\nactivity B\nResponse[A, B] | | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        key = "Response[A, B] | | |"

        # Event 0: A → POSSIBLY_VIOLATED
        state0 = monitor.process_event("t", make_event("A", 0))
        self.assertEqual(state0[key].state, TraceState.POSSIBLY_VIOLATED)

        # Event 1: B → POSSIBLY_SATISFIED
        state1 = monitor.process_event("t", make_event("B", 1))
        self.assertEqual(state1[key].state, TraceState.POSSIBLY_SATISFIED)

        # Finalize → SATISFIED
        final = monitor.finalize_trace("t")
        self.assertEqual(final[key].state, TraceState.SATISFIED)

    def test_state_evolution_existence(self):
        """Existence2[A]: need at least 2 occurrences."""
        model = build_model("activity A\nExistence2[A] | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        key = "Existence2[A] | |"

        # 1 A → POSSIBLY_VIOLATED
        s1 = monitor.process_event("t", make_event("A", 0))
        self.assertEqual(s1[key].state, TraceState.POSSIBLY_VIOLATED)

        # 2 A's → SATISFIED (even as prefix, Existence with count met is SATISFIED)
        s2 = monitor.process_event("t", make_event("A", 1))
        self.assertEqual(s2[key].state, TraceState.SATISFIED)

    def test_multiple_traces_independent(self):
        """Two traces processed in interleaved fashion remain independent."""
        model = build_model("activity A\nactivity B\nResponse[A, B] | | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        key = "Response[A, B] | | |"

        # trace1: A
        monitor.process_event("t1", make_event("A", 0))
        # trace2: B (no activation)
        monitor.process_event("t2", make_event("B", 0))

        # Finalize trace2 first — should be vacuously handled
        f2 = monitor.finalize_trace("t2")

        # Finalize trace1 — A without B → VIOLATED
        f1 = monitor.finalize_trace("t1")
        self.assertEqual(f1[key].state, TraceState.VIOLATED)

    def test_finalize_converts_prefix_to_final_states(self):
        """POSSIBLY_VIOLATED becomes VIOLATED, POSSIBLY_SATISFIED becomes SATISFIED."""
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Absence2[A] | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        # After A: Response is POSSIBLY_VIOLATED, Absence2 is POSSIBLY_SATISFIED
        states = monitor.process_event("t", make_event("A", 0))
        self.assertEqual(states["Response[A, B] | | |"].state, TraceState.POSSIBLY_VIOLATED)
        self.assertEqual(states["Absence2[A] | |"].state, TraceState.POSSIBLY_SATISFIED)

        # Finalize: Response → VIOLATED, Absence2 → SATISFIED
        final = monitor.finalize_trace("t")
        self.assertEqual(final["Response[A, B] | | |"].state, TraceState.VIOLATED)
        self.assertEqual(final["Absence2[A] | |"].state, TraceState.SATISFIED)

    def test_conflict_timeline_via_results_browser(self):
        """Stream events, then build browser and verify conflict timeline per-event."""
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        # Event 0: B (no activation)
        monitor.process_event("t", make_event("B", 0))
        # Event 1: A (activation → conflict)
        monitor.process_event("t", make_event("A", 1))
        # Event 2: B
        monitor.process_event("t", make_event("B", 2))
        monitor.finalize_trace("t")

        browser = monitor.get_results_browser()

        # Event 0: no conflict
        c0 = browser.get_event_conflicts("t", 0)
        self.assertFalse(c0["Response[A, B] | | |"])

        # Event 1: conflict
        c1 = browser.get_event_conflicts("t", 1)
        self.assertTrue(c1["Response[A, B] | | |"])

        # Event 2: conflict persists
        c2 = browser.get_event_conflicts("t", 2)
        self.assertTrue(c2["Response[A, B] | | |"])

    def test_empty_trace_finalize(self):
        """Finalize a trace with only non-matching events should produce appropriate states."""
        model = build_model("activity A\nExistence[A] | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        # Process a non-matching event then finalize.
        monitor.process_event("t", make_event("B", 0))
        final = monitor.finalize_trace("t")
        # Existence1[A] with no A → VIOLATED (key includes cardinality)
        self.assertEqual(final["Existence1[A] | |"].state, TraceState.VIOLATED)

    def test_replay_vs_streaming_identical_states(self):
        """Same trace via replay and streaming must produce identical states at each event."""
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "activity C",
            "Response[A, B] | | |",
            "Precedence[A, B] | | |",
            "Chain Response[B, C] | | |",
            "Not Response[C, A] | | |",
            "Existence2[A] | |",
            "Absence2[C] | |",
        ]))

        trace_names = ["A", "B", "C", "A", "B"]

        # Replay
        replay_mon = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        browser = replay_mon.run(build_d4py_log([trace_names]))

        # Streaming
        stream_mon = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        for i, name in enumerate(trace_names):
            stream_mon.process_event("t", make_event(name, i))
        stream_mon.finalize_trace("t")
        stream_browser = stream_mon.get_results_browser()

        for event_idx in range(len(trace_names)):
            replay_states = browser.get_event_states("case_0", event_idx)
            stream_states = stream_browser.get_event_states("t", event_idx)
            self.assertEqual(replay_states, stream_states,
                             f"Mismatch at event {event_idx}")


if __name__ == "__main__":
    unittest.main()
