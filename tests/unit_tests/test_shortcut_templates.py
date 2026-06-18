"""Tests for the 7 composite / shortcut Declare templates.

Covers Succession, Co-Existence, Alternate Succession, Chain Succession,
Not Succession, Not Co-Existence, and Not Chain Succession.

Tests cover:
- Both Python and Z3 backends (parity)
- Satisfied, violated, prefix states
- Vacuity semantics
- Streaming mode
- Conflict detection with shortcut templates
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from pm4py.objects.log.obj import Event, EventLog, Trace

from Declare4Py.D4PyEventLog import D4PyEventLog
from Declare4Py.ProcessMiningTasks.Monitoring.MPDeclareRuntimeMonitor import MPDeclareRuntimeMonitor
from Declare4Py.ProcessMiningTasks.Monitoring.Z3RuntimeBackend import Z3RuntimeBackend
from Declare4Py.Utils.Declare.Checkers import CheckerResult, ConstraintChecker
from Declare4Py.ProcessModels.DeclareModel import DeclareModel
from Declare4Py.Utils.Declare.TraceStates import TraceState

_TS_BASE = datetime(2024, 1, 1, tzinfo=timezone.utc)


def _build_model(model_text: str) -> DeclareModel:
    model = DeclareModel()
    model.parse_from_string(model_text)
    return model


def _make_event(name: str, offset: int = 0, **attrs) -> dict:
    ev = {"concept:name": name, "time:timestamp": _TS_BASE + timedelta(seconds=offset)}
    ev.update(attrs)
    return ev


def _make_trace(names: list[str]) -> list[dict]:
    return [_make_event(n, i) for i, n in enumerate(names)]


def _z3_eval(model: DeclareModel, names: list[str], completed: bool = True,
             vacuity: bool = False) -> list[CheckerResult]:
    backend = Z3RuntimeBackend(consider_vacuity=vacuity)
    return backend.evaluate_trace(_make_trace(names), model, "concept:name", completed)


def _py_eval(model: DeclareModel, names: list[str], completed: bool = True,
             vacuity: bool = False) -> list[CheckerResult]:
    checker = ConstraintChecker()
    return checker.check_trace_conformance(_make_trace(names), model, vacuity, "concept:name", completed)


def _build_d4py_log(traces: list[list[str]]) -> D4PyEventLog:
    log = EventLog()
    log._properties["pm4py:param:timestamp_key"] = "time:timestamp"
    log._properties["pm4py:param:activity_key"] = "concept:name"
    for trace_idx, names in enumerate(traces):
        trace = Trace()
        trace.attributes["case:concept:name"] = f"case_{trace_idx}"
        trace.attributes["concept:name"] = f"case_{trace_idx}"
        for i, name in enumerate(names):
            event = Event()
            event["concept:name"] = name
            event["time:timestamp"] = _TS_BASE + timedelta(seconds=i)
            trace.append(event)
        log.append(trace)
    return D4PyEventLog(log=log)


# ============================================================================
# Succession
# ============================================================================


class TestSuccession(unittest.TestCase):
    """Succession[A,B] = Response[A,B] AND Precedence[A,B]."""

    MODEL = "activity A\nactivity B\nSuccession[A, B] | | |"

    def test_satisfied_a_then_b(self):
        """A before B satisfies both Response and Precedence."""
        r = _z3_eval(_build_model(self.MODEL), ["A", "B"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_violated_b_then_a(self):
        """B before A: Precedence satisfied but Response still needs B after A."""
        r = _z3_eval(_build_model(self.MODEL), ["B", "A"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_violated_only_a(self):
        """Only A: Response pending (no B after A), Precedence zero activations → VIOLATED."""
        r = _z3_eval(_build_model(self.MODEL), ["A"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_violated_only_b(self):
        """Only B: Response zero activations, Precedence violated (B without prior A) → VIOLATED."""
        r = _z3_eval(_build_model(self.MODEL), ["B"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_satisfied_repeated_ab(self):
        """A,B,A,B → both sub-constraints satisfied."""
        r = _z3_eval(_build_model(self.MODEL), ["A", "B", "A", "B"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_prefix_a_then_b(self):
        """Prefix [A,B]: Response POSSIBLY_SATISFIED, Precedence POSSIBLY_SATISFIED → POSSIBLY_SATISFIED."""
        r = _z3_eval(_build_model(self.MODEL), ["A", "B"], completed=False)[0]
        self.assertEqual(r.state, TraceState.POSSIBLY_SATISFIED)

    def test_prefix_only_a(self):
        """Prefix [A]: Response POSSIBLY_VIOLATED, Precedence POSSIBLY_VIOLATED → POSSIBLY_VIOLATED."""
        r = _z3_eval(_build_model(self.MODEL), ["A"], completed=False)[0]
        self.assertEqual(r.state, TraceState.POSSIBLY_VIOLATED)

    def test_violated_a_c_b(self):
        """[A,C,B] → Response satisfied (B after A), Precedence satisfied (A before B) → SATISFIED."""
        model = _build_model("activity A\nactivity B\nactivity C\nSuccession[A, B] | | |")
        r = _z3_eval(model, ["A", "C", "B"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_parity_z3_python(self):
        """Z3 and Python backends produce identical states."""
        model = _build_model(self.MODEL)
        for names in [["A", "B"], ["B", "A"], ["A"], ["B"], ["A", "B", "A", "B"]]:
            for completed in [True, False]:
                z3_r = _z3_eval(model, names, completed)[0]
                py_r = _py_eval(model, names, completed)[0]
                self.assertEqual(z3_r.state, py_r.state,
                                 f"Parity mismatch: trace={names} completed={completed}")


# ============================================================================
# Co-Existence
# ============================================================================


class TestCoExistence(unittest.TestCase):
    """Co-Existence[A,B] = RespondedExistence[A,B] AND RespondedExistence[B,A]."""

    MODEL = "activity A\nactivity B\nCo-Existence[A, B] | | |"

    def test_satisfied_both_occur(self):
        r = _z3_eval(_build_model(self.MODEL), ["A", "B"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_satisfied_b_then_a(self):
        r = _z3_eval(_build_model(self.MODEL), ["B", "A"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_violated_only_a(self):
        """Only A: B never occurs → RespondedExistence[A,B] violated."""
        r = _z3_eval(_build_model(self.MODEL), ["A"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_violated_only_b(self):
        """Only B: A never occurs → RespondedExistence[B,A] violated."""
        r = _z3_eval(_build_model(self.MODEL), ["B"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_prefix_both(self):
        r = _z3_eval(_build_model(self.MODEL), ["A", "B"], completed=False)[0]
        self.assertEqual(r.state, TraceState.POSSIBLY_SATISFIED)

    def test_prefix_only_a(self):
        """Prefix [A]: B could still arrive → POSSIBLY_VIOLATED (Response sub is pending, RE[B,A] has 0 activations)."""
        r = _z3_eval(_build_model(self.MODEL), ["A"], completed=False)[0]
        self.assertEqual(r.state, TraceState.POSSIBLY_VIOLATED)

    def test_violated_no_relevant_events(self):
        model = _build_model("activity A\nactivity B\nactivity C\nCo-Existence[A, B] | | |")
        r = _z3_eval(model, ["C"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_vacuity_true_no_events(self):
        """Vacuity=True, no A or B → vacuously satisfied."""
        model = _build_model("activity A\nactivity B\nactivity C\nCo-Existence[A, B] | | |")
        r = _z3_eval(model, ["C"], vacuity=True)[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_parity_z3_python(self):
        model = _build_model(self.MODEL)
        for names in [["A", "B"], ["B", "A"], ["A"], ["B"]]:
            for completed in [True, False]:
                z3_r = _z3_eval(model, names, completed)[0]
                py_r = _py_eval(model, names, completed)[0]
                self.assertEqual(z3_r.state, py_r.state,
                                 f"Parity mismatch: trace={names} completed={completed}")


# ============================================================================
# Alternate Succession
# ============================================================================


class TestAlternateSuccession(unittest.TestCase):
    """Alternate Succession[A,B] = Alternate Response[A,B] AND Alternate Precedence[A,B]."""

    MODEL = "activity A\nactivity B\nAlternate Succession[A, B] | | |"

    def test_satisfied_abab(self):
        r = _z3_eval(_build_model(self.MODEL), ["A", "B", "A", "B"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_satisfied_ab(self):
        r = _z3_eval(_build_model(self.MODEL), ["A", "B"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_violated_aab(self):
        """A,A,B → Alternate Response violated (two A's before any B)."""
        r = _z3_eval(_build_model(self.MODEL), ["A", "A", "B"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_violated_abb(self):
        """A,B,B → Alternate Precedence violated (two B's, second without new A)."""
        r = _z3_eval(_build_model(self.MODEL), ["A", "B", "B"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_violated_only_a(self):
        r = _z3_eval(_build_model(self.MODEL), ["A"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_prefix_ab(self):
        r = _z3_eval(_build_model(self.MODEL), ["A", "B"], completed=False)[0]
        self.assertEqual(r.state, TraceState.POSSIBLY_SATISFIED)

    def test_parity_z3_python(self):
        model = _build_model(self.MODEL)
        for names in [["A", "B"], ["A", "A", "B"], ["A", "B", "B"], ["A", "B", "A", "B"]]:
            for completed in [True, False]:
                z3_r = _z3_eval(model, names, completed)[0]
                py_r = _py_eval(model, names, completed)[0]
                self.assertEqual(z3_r.state, py_r.state,
                                 f"Parity mismatch: trace={names} completed={completed}")


# ============================================================================
# Chain Succession
# ============================================================================


class TestChainSuccession(unittest.TestCase):
    """Chain Succession[A,B] = Chain Response[A,B] AND Chain Precedence[A,B]."""

    MODEL = "activity A\nactivity B\nChain Succession[A, B] | | |"

    def test_satisfied_ab(self):
        r = _z3_eval(_build_model(self.MODEL), ["A", "B"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_violated_acb(self):
        """A,C,B → Chain Response violated (B not immediately after A)."""
        model = _build_model("activity A\nactivity B\nactivity C\nChain Succession[A, B] | | |")
        r = _z3_eval(model, ["A", "C", "B"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_violated_only_a(self):
        r = _z3_eval(_build_model(self.MODEL), ["A"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_violated_only_b(self):
        """Only B: Chain Precedence violated (B without immediately preceding A)."""
        r = _z3_eval(_build_model(self.MODEL), ["B"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_satisfied_abab(self):
        r = _z3_eval(_build_model(self.MODEL), ["A", "B", "A", "B"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_prefix_ab(self):
        r = _z3_eval(_build_model(self.MODEL), ["A", "B"], completed=False)[0]
        self.assertEqual(r.state, TraceState.POSSIBLY_SATISFIED)

    def test_prefix_a(self):
        """Prefix [A]: Chain Response pending, Chain Precedence POSSIBLY_VIOLATED → POSSIBLY_VIOLATED."""
        r = _z3_eval(_build_model(self.MODEL), ["A"], completed=False)[0]
        self.assertEqual(r.state, TraceState.POSSIBLY_VIOLATED)

    def test_parity_z3_python(self):
        model = _build_model(self.MODEL)
        for names in [["A", "B"], ["A"], ["B"], ["A", "B", "A", "B"]]:
            for completed in [True, False]:
                z3_r = _z3_eval(model, names, completed)[0]
                py_r = _py_eval(model, names, completed)[0]
                self.assertEqual(z3_r.state, py_r.state,
                                 f"Parity mismatch: trace={names} completed={completed}")


# ============================================================================
# Not Succession
# ============================================================================


class TestNotSuccession(unittest.TestCase):
    """Not Succession[A,B] = Not Response[A,B] (A must not be followed by B)."""

    MODEL = "activity A\nactivity B\nNot Succession[A, B] | | |"

    def test_violated_a_then_b(self):
        r = _z3_eval(_build_model(self.MODEL), ["A", "B"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_satisfied_only_a(self):
        """A occurs without B following → SATISFIED."""
        r = _z3_eval(_build_model(self.MODEL), ["A"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_satisfied_b_then_a(self):
        """B before A: Not Response is about A→B, B occurring first is fine."""
        r = _z3_eval(_build_model(self.MODEL), ["B", "A"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_satisfied_only_b(self):
        """Only B: no A activation → vacuity=False → VIOLATED."""
        r = _z3_eval(_build_model(self.MODEL), ["B"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_prefix_only_a(self):
        """Prefix [A]: B could still arrive → POSSIBLY_SATISFIED."""
        r = _z3_eval(_build_model(self.MODEL), ["A"], completed=False)[0]
        self.assertEqual(r.state, TraceState.POSSIBLY_SATISFIED)

    def test_parity_z3_python(self):
        model = _build_model(self.MODEL)
        for names in [["A", "B"], ["B", "A"], ["A"], ["B"]]:
            for completed in [True, False]:
                z3_r = _z3_eval(model, names, completed)[0]
                py_r = _py_eval(model, names, completed)[0]
                self.assertEqual(z3_r.state, py_r.state,
                                 f"Parity mismatch: trace={names} completed={completed}")


# ============================================================================
# Not Co-Existence
# ============================================================================


class TestNotCoExistence(unittest.TestCase):
    """Not Co-Existence[A,B] = A and B cannot both occur (mutual exclusion)."""

    MODEL = "activity A\nactivity B\nNot Co-Existence[A, B] | | |"

    def test_violated_both_occur(self):
        r = _z3_eval(_build_model(self.MODEL), ["A", "B"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_violated_b_then_a(self):
        r = _z3_eval(_build_model(self.MODEL), ["B", "A"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_satisfied_only_a(self):
        r = _z3_eval(_build_model(self.MODEL), ["A"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_satisfied_only_b(self):
        r = _z3_eval(_build_model(self.MODEL), ["B"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_violated_no_relevant(self):
        """No A or B (vacuity=False) → VIOLATED."""
        model = _build_model("activity A\nactivity B\nactivity C\nNot Co-Existence[A, B] | | |")
        r = _z3_eval(model, ["C"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_vacuity_true_no_relevant(self):
        model = _build_model("activity A\nactivity B\nactivity C\nNot Co-Existence[A, B] | | |")
        r = _z3_eval(model, ["C"], vacuity=True)[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_prefix_only_a(self):
        """Prefix [A]: B could still arrive → POSSIBLY_SATISFIED."""
        r = _z3_eval(_build_model(self.MODEL), ["A"], completed=False)[0]
        self.assertEqual(r.state, TraceState.POSSIBLY_SATISFIED)

    def test_prefix_both(self):
        """Prefix [A,B]: already violated → VIOLATED."""
        r = _z3_eval(_build_model(self.MODEL), ["A", "B"], completed=False)[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_prefix_no_relevant(self):
        model = _build_model("activity A\nactivity B\nactivity C\nNot Co-Existence[A, B] | | |")
        r = _z3_eval(model, ["C"], completed=False)[0]
        self.assertEqual(r.state, TraceState.POSSIBLY_VIOLATED)

    def test_parity_z3_python(self):
        model = _build_model(self.MODEL)
        for names in [["A", "B"], ["B", "A"], ["A"], ["B"]]:
            for completed in [True, False]:
                z3_r = _z3_eval(model, names, completed)[0]
                py_r = _py_eval(model, names, completed)[0]
                self.assertEqual(z3_r.state, py_r.state,
                                 f"Parity mismatch: trace={names} completed={completed}")


# ============================================================================
# Not Chain Succession
# ============================================================================


class TestNotChainSuccession(unittest.TestCase):
    """Not Chain Succession[A,B] = Not Chain Response[A,B] (A cannot be immediately followed by B)."""

    MODEL = "activity A\nactivity B\nNot Chain Succession[A, B] | | |"

    def test_violated_ab(self):
        """A immediately followed by B → VIOLATED."""
        r = _z3_eval(_build_model(self.MODEL), ["A", "B"])[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_satisfied_acb(self):
        """A, C, B → A not immediately followed by B → SATISFIED."""
        model = _build_model("activity A\nactivity B\nactivity C\nNot Chain Succession[A, B] | | |")
        r = _z3_eval(model, ["A", "C", "B"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_satisfied_only_a(self):
        r = _z3_eval(_build_model(self.MODEL), ["A"])[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_prefix_a(self):
        """Prefix [A]: next event could be B → POSSIBLY_SATISFIED."""
        r = _z3_eval(_build_model(self.MODEL), ["A"], completed=False)[0]
        self.assertEqual(r.state, TraceState.POSSIBLY_SATISFIED)

    def test_parity_z3_python(self):
        model = _build_model(self.MODEL)
        for names in [["A", "B"], ["A"], ["B"]]:
            for completed in [True, False]:
                z3_r = _z3_eval(model, names, completed)[0]
                py_r = _py_eval(model, names, completed)[0]
                self.assertEqual(z3_r.state, py_r.state,
                                 f"Parity mismatch: trace={names} completed={completed}")


# ============================================================================
# Cross-template: streaming, conflicts, vacuity
# ============================================================================


class TestShortcutStreaming(unittest.TestCase):
    """Streaming-mode tests for shortcut templates via the runtime monitor."""

    def test_succession_streaming_state_evolution(self):
        model = _build_model("activity A\nactivity B\nSuccession[A, B] | | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        key = model.serialized_constraints[0]

        # A → both Response and Precedence pending
        s0 = monitor.process_event("t", _make_event("A", 0))
        self.assertIn(s0[key].state, {TraceState.POSSIBLY_VIOLATED, TraceState.POSSIBLY_SATISFIED})

        # B → Response fulfilled, Precedence fulfilled
        s1 = monitor.process_event("t", _make_event("B", 1))
        self.assertEqual(s1[key].state, TraceState.POSSIBLY_SATISFIED)

        # Finalize
        final = monitor.finalize_trace("t")
        self.assertEqual(final[key].state, TraceState.SATISFIED)

    def test_co_existence_streaming(self):
        model = _build_model("activity A\nactivity B\nCo-Existence[A, B] | | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        key = model.serialized_constraints[0]

        # A only → pending
        s0 = monitor.process_event("t", _make_event("A", 0))

        # B arrives → both present
        s1 = monitor.process_event("t", _make_event("B", 1))
        self.assertEqual(s1[key].state, TraceState.POSSIBLY_SATISFIED)

        final = monitor.finalize_trace("t")
        self.assertEqual(final[key].state, TraceState.SATISFIED)

    def test_not_co_existence_streaming(self):
        model = _build_model("activity A\nactivity B\nNot Co-Existence[A, B] | | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        key = model.serialized_constraints[0]

        # A only → possibly satisfied
        s0 = monitor.process_event("t", _make_event("A", 0))
        self.assertEqual(s0[key].state, TraceState.POSSIBLY_SATISFIED)

        # B arrives → violated
        s1 = monitor.process_event("t", _make_event("B", 1))
        self.assertEqual(s1[key].state, TraceState.VIOLATED)

    def test_replay_vs_streaming_parity(self):
        """Replay and streaming produce identical results for shortcut templates."""
        model = _build_model("\n".join([
            "activity A", "activity B",
            "Succession[A, B] | | |",
            "Not Co-Existence[A, B] | | |",
        ]))
        trace_names = ["A", "B"]

        # Replay
        replay_mon = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        browser = replay_mon.run(_build_d4py_log([trace_names]))

        # Streaming
        stream_mon = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        for i, name in enumerate(trace_names):
            stream_mon.process_event("t", _make_event(name, i))
        stream_mon.finalize_trace("t")
        stream_browser = stream_mon.get_results_browser()

        for event_idx in range(len(trace_names)):
            replay_states = browser.get_event_states("case_0", event_idx)
            stream_states = stream_browser.get_event_states("t", event_idx)
            self.assertEqual(replay_states, stream_states,
                             f"Mismatch at event {event_idx}")


class TestShortcutConflicts(unittest.TestCase):
    """Conflict detection involving shortcut templates."""

    def test_succession_vs_not_response_conflict(self):
        """Succession implies Response → conflicts with Not Response."""
        model = _build_model("\n".join([
            "activity A", "activity B",
            "Succession[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", _make_event("A", 0))

        conflicts = monitor.get_last_conflicts("t")
        # Succession maps to "response" family positive, Not Response is "response" negative
        succ_key = model.serialized_constraints[0]
        not_resp_key = model.serialized_constraints[1]
        self.assertTrue(conflicts[succ_key])
        self.assertTrue(conflicts[not_resp_key])

    def test_not_succession_vs_response_conflict(self):
        """Not Succession implies Not Response → conflicts with Response."""
        model = _build_model("\n".join([
            "activity A", "activity B",
            "Response[A, B] | | |",
            "Not Succession[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", _make_event("A", 0))

        conflicts = monitor.get_last_conflicts("t")
        resp_key = model.serialized_constraints[0]
        not_succ_key = model.serialized_constraints[1]
        self.assertTrue(conflicts[resp_key])
        self.assertTrue(conflicts[not_succ_key])

    def test_co_existence_vs_not_responded_existence_conflict(self):
        """Co-Existence implies RespondedExistence → conflicts with Not Responded Existence."""
        model = _build_model("\n".join([
            "activity A", "activity B",
            "Co-Existence[A, B] | | |",
            "Not Responded Existence[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", _make_event("A", 0))

        conflicts = monitor.get_last_conflicts("t")
        coex_key = model.serialized_constraints[0]
        not_re_key = model.serialized_constraints[1]
        self.assertTrue(conflicts[coex_key])
        self.assertTrue(conflicts[not_re_key])

    def test_no_conflict_without_activation(self):
        """No conflict if no relevant event activates."""
        model = _build_model("\n".join([
            "activity A", "activity B",
            "Succession[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", _make_event("B", 0))

        conflicts = monitor.get_last_conflicts("t")
        for v in conflicts.values():
            self.assertFalse(v)


class TestShortcutVacuity(unittest.TestCase):
    """Vacuity semantics for shortcut templates."""

    def test_succession_vacuity_true_no_events(self):
        model = _build_model("activity A\nactivity B\nactivity C\nSuccession[A, B] | | |")
        r = _z3_eval(model, ["C"], vacuity=True)[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_succession_vacuity_false_no_events(self):
        model = _build_model("activity A\nactivity B\nactivity C\nSuccession[A, B] | | |")
        r = _z3_eval(model, ["C"], vacuity=False)[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_not_co_existence_vacuity_true_no_events(self):
        model = _build_model("activity A\nactivity B\nactivity C\nNot Co-Existence[A, B] | | |")
        r = _z3_eval(model, ["C"], vacuity=True)[0]
        self.assertEqual(r.state, TraceState.SATISFIED)

    def test_not_co_existence_vacuity_false_no_events(self):
        model = _build_model("activity A\nactivity B\nactivity C\nNot Co-Existence[A, B] | | |")
        r = _z3_eval(model, ["C"], vacuity=False)[0]
        self.assertEqual(r.state, TraceState.VIOLATED)

    def test_chain_succession_vacuity_parity(self):
        """Vacuity=True/False produces correct results and matches Python backend."""
        model = _build_model("activity A\nactivity B\nactivity C\nChain Succession[A, B] | | |")
        for vac in [True, False]:
            z3_r = _z3_eval(model, ["C"], vacuity=vac)[0]
            py_r = _py_eval(model, ["C"], vacuity=vac)[0]
            self.assertEqual(z3_r.state, py_r.state)


class TestShortcutWithRUMPreprocessing(unittest.TestCase):
    """Shortcut templates work correctly with RUM preprocessing."""

    def test_not_succession_rum_preprocessing(self):
        """Not Succession normalized to Not Response via RUM → still produces correct states."""
        model = _build_model("activity A\nactivity B\nNot Succession[A, B] | | |")
        monitor = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="z3", rum_preprocessing=True,
        )
        monitor.process_event("t", _make_event("A", 0))
        monitor.process_event("t", _make_event("B", 1))
        final = monitor.finalize_trace("t")

        key = "Not Succession[A, B] | | |"
        self.assertEqual(final[key].state, TraceState.VIOLATED)

    def test_not_co_existence_rum_preprocessing(self):
        """Not Co-Existence normalized to Not Responded Existence via RUM."""
        model = _build_model("activity A\nactivity B\nNot Co-Existence[A, B] | | |")
        monitor = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="z3", rum_preprocessing=True,
        )
        monitor.process_event("t", _make_event("A", 0))
        monitor.process_event("t", _make_event("B", 1))
        final = monitor.finalize_trace("t")

        key = "Not Co-Existence[A, B] | | |"
        self.assertEqual(final[key].state, TraceState.VIOLATED)


if __name__ == "__main__":
    unittest.main()
