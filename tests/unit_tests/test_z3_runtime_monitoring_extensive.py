"""Extensive Z3 runtime monitoring tests.

Covers every Z3-dispatched template, all 5 early conflict detection families,
shortcut/fallback templates, edge cases, data/correlation conditions, vacuity,
and streaming vs replay parity.

All tests use ``backend="z3"`` unless explicitly comparing against the Python
backend for parity.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest

from pm4py.objects.log.obj import Event, EventLog, Trace

from Declare4Py.D4PyEventLog import D4PyEventLog
from Declare4Py.ProcessMiningTasks.Monitoring.MPDeclareRuntimeMonitor import MPDeclareRuntimeMonitor
from Declare4Py.ProcessMiningTasks.Monitoring.Z3RuntimeBackend import Z3RuntimeBackend
from Declare4Py.ProcessModels.DeclareModel import DeclareModel, DeclareModelTemplate
from Declare4Py.Utils.Declare.Checkers import ConstraintChecker
from Declare4Py.Utils.Declare.TraceStates import TraceState

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_TS_BASE = datetime(2024, 1, 1, tzinfo=timezone.utc)


def _build_model(model_text: str) -> DeclareModel:
    model = DeclareModel()
    model.parse_from_string(model_text)
    return model


def _build_d4py_log(traces: list[list[str]]) -> D4PyEventLog:
    log = EventLog()
    log._properties["pm4py:param:timestamp_key"] = "time:timestamp"
    log._properties["pm4py:param:activity_key"] = "concept:name"

    for trace_idx, event_names in enumerate(traces):
        trace = Trace()
        trace.attributes["case:concept:name"] = f"case_{trace_idx}"
        trace.attributes["concept:name"] = f"case_{trace_idx}"

        for event_idx, event_name in enumerate(event_names):
            event = Event()
            event["concept:name"] = event_name
            event["time:timestamp"] = _TS_BASE + timedelta(seconds=event_idx)
            trace.append(event)

        log.append(trace)

    return D4PyEventLog(log=log)


def _build_d4py_log_from_events(traces: list[list[dict]]) -> D4PyEventLog:
    log = EventLog()
    log._properties["pm4py:param:timestamp_key"] = "time:timestamp"
    log._properties["pm4py:param:activity_key"] = "concept:name"

    for trace_idx, event_dicts in enumerate(traces):
        trace = Trace()
        trace.attributes["case:concept:name"] = f"case_{trace_idx}"
        trace.attributes["concept:name"] = f"case_{trace_idx}"

        for event_idx, event_values in enumerate(event_dicts):
            event = Event()
            for key, value in event_values.items():
                event[key] = value
            if "time:timestamp" not in event:
                event["time:timestamp"] = _TS_BASE + timedelta(seconds=event_idx)
            trace.append(event)

        log.append(trace)

    return D4PyEventLog(log=log)


def _make_event(name: str, offset_seconds: int = 0, **attrs) -> dict:
    """Convenience factory for a minimal event dict."""
    ev: dict = {
        "concept:name": name,
        "time:timestamp": _TS_BASE + timedelta(seconds=offset_seconds),
    }
    ev.update(attrs)
    return ev


def _z3_evaluate(model: DeclareModel, trace_names: list[str], completed: bool = True):
    """Evaluate a trace against a model using the Z3 backend directly."""
    backend = Z3RuntimeBackend(consider_vacuity=False)
    trace = [_make_event(n, i) for i, n in enumerate(trace_names)]
    return backend.evaluate_trace(trace, model, "concept:name", completed)


# ============================================================================
# Phase 2: Z3 Template Evaluation Tests
# ============================================================================


class TestZ3UnaryTemplates(unittest.TestCase):
    """Tests for Existence, Absence, Exactly, Init, End on the Z3 backend."""

    # --- Existence ---

    def test_existence_satisfied(self):
        model = _build_model("activity A\nExistence2[A] | |")
        result = _z3_evaluate(model, ["A", "A"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_existence_violated(self):
        model = _build_model("activity A\nExistence2[A] | |")
        result = _z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_existence_prefix(self):
        model = _build_model("activity A\nExistence2[A] | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    def test_existence_exactly_at_threshold(self):
        model = _build_model("activity A\nExistence3[A] | |")
        result = _z3_evaluate(model, ["A", "A", "A"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_existence_over_threshold(self):
        model = _build_model("activity A\nExistence2[A] | |")
        result = _z3_evaluate(model, ["A", "A", "A"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    # --- Absence ---

    def test_absence_satisfied(self):
        model = _build_model("activity A\nactivity B\nAbsence2[A] | |")
        result = _z3_evaluate(model, ["B", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_absence_violated(self):
        model = _build_model("activity A\nAbsence2[A] | |")
        result = _z3_evaluate(model, ["A", "A"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_absence_prefix_under_threshold(self):
        model = _build_model("activity A\nAbsence2[A] | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_absence_single_occurrence_satisfied(self):
        model = _build_model("activity A\nAbsence2[A] | |")
        result = _z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    # --- Exactly ---

    def test_exactly_satisfied(self):
        model = _build_model("activity A\nExactly2[A] | |")
        result = _z3_evaluate(model, ["A", "A"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_exactly_violated_over(self):
        model = _build_model("activity A\nExactly2[A] | |")
        result = _z3_evaluate(model, ["A", "A", "A"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_exactly_violated_under(self):
        model = _build_model("activity A\nExactly2[A] | |")
        result = _z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_exactly_prefix_under(self):
        model = _build_model("activity A\nExactly2[A] | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    def test_exactly_prefix_at(self):
        model = _build_model("activity A\nExactly2[A] | |")
        result = _z3_evaluate(model, ["A", "A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    # --- Init ---

    def test_init_satisfied(self):
        model = _build_model("activity A\nactivity B\nInit[A] | |")
        result = _z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_init_violated(self):
        model = _build_model("activity A\nactivity B\nInit[A] | |")
        result = _z3_evaluate(model, ["B", "A"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_init_empty_trace_completed(self):
        model = _build_model("activity A\nInit[A] | |")
        result = _z3_evaluate(model, [], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_init_empty_trace_prefix(self):
        model = _build_model("activity A\nInit[A] | |")
        result = _z3_evaluate(model, [], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    # --- End ---

    def test_end_satisfied(self):
        model = _build_model("activity A\nactivity B\nEnd[A] | |")
        result = _z3_evaluate(model, ["B", "A"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_end_violated(self):
        model = _build_model("activity A\nactivity B\nEnd[A] | |")
        result = _z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_end_empty_trace_completed(self):
        model = _build_model("activity A\nEnd[A] | |")
        result = _z3_evaluate(model, [], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_end_empty_trace_prefix(self):
        model = _build_model("activity A\nEnd[A] | |")
        result = _z3_evaluate(model, [], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)


class TestZ3BinaryPositiveTemplates(unittest.TestCase):
    """Tests for Choice, Exclusive Choice, Responded Existence, Response,
    Alternate Response, Chain Response, Precedence, Alternate Precedence,
    Chain Precedence — all via Z3 backend."""

    # --- Choice ---

    def test_choice_satisfied_a(self):
        model = _build_model("activity A\nactivity B\nChoice[A, B] | | |")
        result = _z3_evaluate(model, ["A"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_choice_satisfied_b(self):
        model = _build_model("activity A\nactivity B\nChoice[A, B] | | |")
        result = _z3_evaluate(model, ["B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_choice_satisfied_both(self):
        model = _build_model("activity A\nactivity B\nChoice[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_choice_violated(self):
        model = _build_model("activity A\nactivity B\nactivity C\nChoice[A, B] | | |")
        result = _z3_evaluate(model, ["C", "C"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_choice_prefix(self):
        model = _build_model("activity A\nactivity B\nactivity C\nChoice[A, B] | | |")
        result = _z3_evaluate(model, ["C"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    # --- Exclusive Choice ---

    def test_exclusive_choice_satisfied(self):
        model = _build_model("activity A\nactivity B\nExclusive Choice[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_exclusive_choice_violated_both(self):
        model = _build_model("activity A\nactivity B\nExclusive Choice[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_exclusive_choice_violated_neither(self):
        model = _build_model("activity A\nactivity B\nactivity C\nExclusive Choice[A, B] | | |")
        result = _z3_evaluate(model, ["C"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_exclusive_choice_prefix_one(self):
        model = _build_model("activity A\nactivity B\nExclusive Choice[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_exclusive_choice_prefix_none(self):
        model = _build_model("activity A\nactivity B\nactivity C\nExclusive Choice[A, B] | | |")
        result = _z3_evaluate(model, ["C"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    # --- Responded Existence ---

    def test_responded_existence_satisfied(self):
        model = _build_model("activity A\nactivity B\nResponded Existence[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_responded_existence_satisfied_b_before_a(self):
        """B can appear before A and still satisfy the constraint."""
        model = _build_model("activity A\nactivity B\nResponded Existence[A, B] | | |")
        result = _z3_evaluate(model, ["B", "A"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_responded_existence_violated(self):
        model = _build_model("activity A\nactivity B\nResponded Existence[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_responded_existence_prefix(self):
        """A activated, B not yet seen — B could still arrive → POSSIBLY_SATISFIED."""
        model = _build_model("activity A\nactivity B\nResponded Existence[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_responded_existence_prefix_fulfilled(self):
        model = _build_model("activity A\nactivity B\nResponded Existence[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    # --- Response ---

    def test_response_satisfied(self):
        model = _build_model("activity A\nactivity B\nResponse[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_response_violated(self):
        model = _build_model("activity A\nactivity B\nResponse[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_response_possibly_violated(self):
        model = _build_model("activity A\nactivity B\nResponse[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    def test_response_possibly_satisfied(self):
        model = _build_model("activity A\nactivity B\nResponse[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_response_multiple_activations(self):
        """Two activations, both fulfilled."""
        model = _build_model("activity A\nactivity B\nResponse[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B", "A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_response_unfulfilled_second_activation(self):
        model = _build_model("activity A\nactivity B\nResponse[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B", "A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    # --- Alternate Response ---

    def test_alternate_response_satisfied(self):
        model = _build_model("activity A\nactivity B\nAlternate Response[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B", "A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_alternate_response_violated_consecutive_activations(self):
        """A, A, B — second A before first B violates alternation."""
        model = _build_model("activity A\nactivity B\nAlternate Response[A, B] | | |")
        result = _z3_evaluate(model, ["A", "A", "B"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_alternate_response_prefix_pending(self):
        model = _build_model("activity A\nactivity B\nAlternate Response[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    def test_alternate_response_single_pair_prefix(self):
        model = _build_model("activity A\nactivity B\nAlternate Response[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    # --- Chain Response ---

    def test_chain_response_satisfied(self):
        model = _build_model("activity A\nactivity B\nChain Response[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_chain_response_violated_gap(self):
        """A, C, B — B does not immediately follow A."""
        model = _build_model("activity A\nactivity B\nactivity C\nChain Response[A, B] | | |")
        result = _z3_evaluate(model, ["A", "C", "B"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_chain_response_prefix_pending(self):
        """A is the last event, next event could be B."""
        model = _build_model("activity A\nactivity B\nChain Response[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    def test_chain_response_prefix_fulfilled(self):
        model = _build_model("activity A\nactivity B\nChain Response[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_chain_response_violated_at_end(self):
        """A at end of completed trace — no next event."""
        model = _build_model("activity A\nactivity B\nChain Response[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    # --- Precedence ---

    def test_precedence_satisfied(self):
        model = _build_model("activity A\nactivity B\nPrecedence[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_precedence_violated(self):
        """B occurs without prior A."""
        model = _build_model("activity A\nactivity B\nPrecedence[A, B] | | |")
        result = _z3_evaluate(model, ["B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_precedence_prefix_no_b(self):
        """Only A seen, B not yet — no B activation so vacuity zero → POSSIBLY_VIOLATED."""
        model = _build_model("activity A\nactivity B\nPrecedence[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        # Precedence is activated by B (the target activity), so with only A
        # there are 0 activations → vacuity_zero with completed=False → POSSIBLY_VIOLATED
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    def test_precedence_b_after_a(self):
        model = _build_model("activity A\nactivity B\nPrecedence[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B", "A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    # --- Alternate Precedence ---

    def test_alternate_precedence_satisfied(self):
        model = _build_model("activity A\nactivity B\nAlternate Precedence[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B", "A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_alternate_precedence_violated_consecutive_bs(self):
        """A, B, B — second B without a new A in between."""
        model = _build_model("activity A\nactivity B\nAlternate Precedence[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B", "B"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_alternate_precedence_prefix(self):
        """Only A seen, no B activation → vacuity zero → POSSIBLY_VIOLATED."""
        model = _build_model("activity A\nactivity B\nAlternate Precedence[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    # --- Chain Precedence ---

    def test_chain_precedence_satisfied(self):
        model = _build_model("activity A\nactivity B\nChain Precedence[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_chain_precedence_violated_gap(self):
        """C, B — B not immediately preceded by A."""
        model = _build_model("activity A\nactivity B\nactivity C\nChain Precedence[A, B] | | |")
        result = _z3_evaluate(model, ["C", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_chain_precedence_violated_first_position(self):
        """B as very first event — no predecessor."""
        model = _build_model("activity A\nactivity B\nChain Precedence[A, B] | | |")
        result = _z3_evaluate(model, ["B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_chain_precedence_prefix(self):
        """Only A seen, no B activation → vacuity zero → POSSIBLY_VIOLATED."""
        model = _build_model("activity A\nactivity B\nChain Precedence[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)


class TestZ3BinaryNegativeTemplates(unittest.TestCase):
    """Tests for Not Responded Existence, Not Response, Not Precedence,
    Not Chain Response, Not Chain Precedence."""

    # --- Not Responded Existence ---

    def test_not_responded_existence_satisfied(self):
        """A occurs but B never does — satisfied."""
        model = _build_model("activity A\nactivity B\nNot Responded Existence[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_not_responded_existence_violated(self):
        """A occurs and B also occurs — violated."""
        model = _build_model("activity A\nactivity B\nNot Responded Existence[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_not_responded_existence_prefix(self):
        """A occurred, no B yet — possibly satisfied (B could still arrive)."""
        model = _build_model("activity A\nactivity B\nNot Responded Existence[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    # --- Not Response ---

    def test_not_response_satisfied(self):
        """A occurs, B never follows — satisfied."""
        model = _build_model("activity A\nactivity B\nNot Response[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_not_response_violated(self):
        """A occurs, then B follows — violated."""
        model = _build_model("activity A\nactivity B\nNot Response[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_not_response_prefix(self):
        """A occurred, B hasn't appeared yet — possibly satisfied."""
        model = _build_model("activity A\nactivity B\nNot Response[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_not_response_b_before_a(self):
        """B before A should not count as a violation (B must follow A)."""
        model = _build_model("activity A\nactivity B\nNot Response[A, B] | | |")
        result = _z3_evaluate(model, ["B", "A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    # --- Not Precedence ---

    def test_not_precedence_satisfied(self):
        """B occurs but A never preceded it — satisfied."""
        model = _build_model("activity A\nactivity B\nNot Precedence[A, B] | | |")
        result = _z3_evaluate(model, ["B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_not_precedence_violated(self):
        """A occurred before B — violated."""
        model = _build_model("activity A\nactivity B\nNot Precedence[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_not_precedence_prefix(self):
        """Only A seen, no B activation → vacuity zero → POSSIBLY_VIOLATED."""
        model = _build_model("activity A\nactivity B\nNot Precedence[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        # Not Precedence is activated by B, so with only A: 0 activations → vacuity zero
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    # --- Not Chain Response ---

    def test_not_chain_response_satisfied(self):
        """A occurs but next event is not B — satisfied."""
        model = _build_model("activity A\nactivity B\nactivity C\nNot Chain Response[A, B] | | |")
        result = _z3_evaluate(model, ["A", "C"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_not_chain_response_violated(self):
        """A immediately followed by B — violated."""
        model = _build_model("activity A\nactivity B\nNot Chain Response[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_not_chain_response_prefix_pending(self):
        """A is last event, next could be B — possibly satisfied."""
        model = _build_model("activity A\nactivity B\nNot Chain Response[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_not_chain_response_a_end_completed(self):
        """A at end of completed trace — no next event so no violation."""
        model = _build_model("activity A\nactivity B\nNot Chain Response[A, B] | | |")
        result = _z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    # --- Not Chain Precedence ---

    def test_not_chain_precedence_satisfied(self):
        """B occurs but predecessor is not A — satisfied."""
        model = _build_model("activity A\nactivity B\nactivity C\nNot Chain Precedence[A, B] | | |")
        result = _z3_evaluate(model, ["C", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_not_chain_precedence_violated(self):
        """A immediately before B — violated."""
        model = _build_model("activity A\nactivity B\nNot Chain Precedence[A, B] | | |")
        result = _z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_not_chain_precedence_b_first(self):
        """B as very first event (no predecessor) — satisfied."""
        model = _build_model("activity A\nactivity B\nNot Chain Precedence[A, B] | | |")
        result = _z3_evaluate(model, ["B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)


class TestZ3ShortcutTemplates(unittest.TestCase):
    """Shortcut templates (Succession, Co-Existence, etc.) fall back to the
    Python ConstraintChecker.  Several of these templates are not yet
    implemented in the Python checker, so the Z3 fallback raises an
    IndexError.  We test both scenarios: templates that work via fallback
    and templates that are known-unimplemented (expected error)."""

    def _assert_parity(self, model_text: str, traces: list[list[str]]):
        model = _build_model(model_text)
        for trace_names in traces:
            trace = [_make_event(n, i) for i, n in enumerate(trace_names)]
            python_backend = ConstraintChecker()
            python_results = python_backend.check_trace_conformance(
                trace, model, consider_vacuity=False, concept_name="concept:name", completed=True,
            )
            z3_backend = Z3RuntimeBackend(consider_vacuity=False)
            z3_results = z3_backend.evaluate_trace(trace, model, "concept:name", True)

            for idx in range(len(python_results)):
                self.assertEqual(
                    python_results[idx].state, z3_results[idx].state,
                    f"State mismatch at constraint {idx} for trace {trace_names}",
                )

    def _assert_fallback_crashes_for_unimplemented(self, model_text: str, trace: list[str]):
        """Verify that an unimplemented shortcut template raises when the
        Z3 backend falls back to the Python checker."""
        model = _build_model(model_text)
        events = [_make_event(n, i) for i, n in enumerate(trace)]
        z3_backend = Z3RuntimeBackend(consider_vacuity=False)
        with self.assertRaises((IndexError, AttributeError)):
            z3_backend.evaluate_trace(events, model, "concept:name", True)

    def test_succession_fallback_unimplemented(self):
        self._assert_fallback_crashes_for_unimplemented(
            "activity A\nactivity B\nSuccession[A, B] | | |", ["A", "B"],
        )

    def test_co_existence_fallback_unimplemented(self):
        self._assert_fallback_crashes_for_unimplemented(
            "activity A\nactivity B\nCo-Existence[A, B] | | |", ["A", "B"],
        )

    def test_alternate_succession_fallback_unimplemented(self):
        self._assert_fallback_crashes_for_unimplemented(
            "activity A\nactivity B\nAlternate Succession[A, B] | | |", ["A", "B"],
        )

    def test_chain_succession_fallback_unimplemented(self):
        self._assert_fallback_crashes_for_unimplemented(
            "activity A\nactivity B\nChain Succession[A, B] | | |", ["A", "B"],
        )

    def test_not_succession_fallback_unimplemented(self):
        self._assert_fallback_crashes_for_unimplemented(
            "activity A\nactivity B\nNot Succession[A, B] | | |", ["A", "B"],
        )

    def test_not_co_existence_fallback_unimplemented(self):
        self._assert_fallback_crashes_for_unimplemented(
            "activity A\nactivity B\nNot Co-Existence[A, B] | | |", ["A", "B"],
        )

    def test_not_chain_succession_fallback_unimplemented(self):
        self._assert_fallback_crashes_for_unimplemented(
            "activity A\nactivity B\nNot Chain Succession[A, B] | | |", ["A", "B"],
        )


# ============================================================================
# Phase 3: Z3 vs Python Comprehensive Parity
# ============================================================================


class TestZ3PythonParity(unittest.TestCase):
    """Comprehensive parity tests: all natively dispatched Z3 templates
    must produce the same trace states as the Python ConstraintChecker."""

    def _assert_all_states_match(self, model: DeclareModel, traces: list[list[str]]):
        event_log = _build_d4py_log(traces)
        python_mon = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="python")
        z3_mon = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        py_results = python_mon.run(event_log)
        z3_results = z3_mon.run(event_log)

        for trace_idx in range(len(traces)):
            trace_id = f"case_{trace_idx}"
            py_timeline = py_results.get_trace_timeline(trace_id)
            z3_timeline = z3_results.get_trace_timeline(trace_id)
            self.assertEqual(len(py_timeline), len(z3_timeline),
                             f"Timeline length mismatch for {trace_id}")

            for event_idx in range(len(py_timeline)):
                py_states = py_results.get_event_states(trace_id, event_idx)
                z3_states = z3_results.get_event_states(trace_id, event_idx)
                self.assertEqual(py_states, z3_states,
                                 f"State mismatch at {trace_id}, event {event_idx}")

    def test_all_native_templates_parity(self):
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "activity C",
            "Existence2[A] | |",
            "Absence2[C] | |",
            "Exactly1[B] | |",
            "Init[A] | |",
            "End[B] | |",
            "Choice[A, B] | | |",
            "Exclusive Choice[A, C] | | |",
            "Responded Existence[A, B] | | |",
            "Response[A, B] | | |",
            "Alternate Response[A, B] | | |",
            "Chain Response[A, B] | | |",
            "Precedence[A, B] | | |",
            "Alternate Precedence[A, B] | | |",
            "Chain Precedence[A, B] | | |",
            "Not Responded Existence[A, C] | | |",
            "Not Response[A, C] | | |",
            "Not Precedence[C, A] | | |",
            "Not Chain Response[A, C] | | |",
            "Not Chain Precedence[C, A] | | |",
        ]))

        traces = [
            ["A", "B", "C"],
            ["A", "A", "B"],
            ["B", "A", "C"],
            ["A", "B", "A", "B"],
            ["C", "A"],
            ["A"],
            ["B"],
        ]
        self._assert_all_states_match(model, traces)

    def test_parity_with_activation_conditions(self):
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] |A.segment is premium | |",
            "Not Response[A, B] |A.segment is premium | |",
        ]))

        traces_data = [
            [{"concept:name": "A", "segment": "premium"}, {"concept:name": "B"}],
            [{"concept:name": "A", "segment": "basic"}, {"concept:name": "B"}],
            [{"concept:name": "A", "segment": "premium"}],
        ]
        event_log = _build_d4py_log_from_events(traces_data)

        py_mon = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="python")
        z3_mon = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        py_res = py_mon.run(event_log)
        z3_res = z3_mon.run(event_log)

        for tid in ["case_0", "case_1", "case_2"]:
            py_tl = py_res.get_trace_timeline(tid)
            for eidx in range(len(py_tl)):
                self.assertEqual(
                    py_res.get_event_states(tid, eidx),
                    z3_res.get_event_states(tid, eidx),
                    f"Mismatch at {tid} event {eidx}",
                )

    def test_parity_with_correlation_conditions(self):
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | |T.value > 10 |",
        ]))

        traces_data = [
            [{"concept:name": "A"}, {"concept:name": "B", "value": 20}],
            [{"concept:name": "A"}, {"concept:name": "B", "value": 5}],
        ]
        event_log = _build_d4py_log_from_events(traces_data)

        py_mon = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="python")
        z3_mon = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        py_res = py_mon.run(event_log)
        z3_res = z3_mon.run(event_log)

        for tid in ["case_0", "case_1"]:
            py_tl = py_res.get_trace_timeline(tid)
            for eidx in range(len(py_tl)):
                self.assertEqual(
                    py_res.get_event_states(tid, eidx),
                    z3_res.get_event_states(tid, eidx),
                )


# ============================================================================
# Phase 4: Early Conflict Detection
# ============================================================================


class TestZ3EarlyConflictDetection(unittest.TestCase):
    """Z3-based semantic conflict detection: obligation families, explanation
    payloads, polarity, data-condition gating, and multi-family conflicts."""

    # --- Per-family conflict tests ---

    def _assert_conflict_pair(self, positive_template: str, negative_template: str,
                              activation_events: list[dict],
                              obligation_family: str):
        """Generic helper: two contradicting constraints should produce a
        conflict after the activation events are streamed."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            f"{positive_template}[A, B] | | |",
            f"{negative_template}[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        for event in activation_events:
            monitor.process_event("t", event)

        conflicts = monitor.get_last_conflicts("t")
        explanations = monitor.get_last_conflict_explanations("t")

        pos_key = f"{positive_template}[A, B] | | |"
        neg_key = f"{negative_template}[A, B] | | |"

        self.assertTrue(conflicts[pos_key], f"Expected conflict on {pos_key}")
        self.assertTrue(conflicts[neg_key], f"Expected conflict on {neg_key}")

        pos_expl = explanations[pos_key]
        neg_expl = explanations[neg_key]
        self.assertIsNotNone(pos_expl)
        self.assertIsNotNone(neg_expl)
        assert pos_expl is not None and neg_expl is not None

        self.assertEqual(pos_expl["obligation_family"], obligation_family)
        self.assertEqual(neg_expl["obligation_family"], obligation_family)
        self.assertEqual(pos_expl["polarity"], "positive")
        self.assertEqual(neg_expl["polarity"], "negative")

        self.assertIn(neg_key, pos_expl["contradicting_constraints"])
        self.assertIn(pos_key, neg_expl["contradicting_constraints"])

    def test_conflict_response_family(self):
        self._assert_conflict_pair(
            "Response", "Not Response",
            [_make_event("A", 0)],
            "response",
        )

    def test_conflict_chain_response_family(self):
        self._assert_conflict_pair(
            "Chain Response", "Not Chain Response",
            [_make_event("A", 0)],
            "chain_response",
        )

    def test_conflict_responded_existence_family(self):
        self._assert_conflict_pair(
            "Responded Existence", "Not Responded Existence",
            [_make_event("A", 0)],
            "responded_existence",
        )

    def test_conflict_precedence_family(self):
        # Precedence is activated by B (the target), so we need both A and B.
        self._assert_conflict_pair(
            "Precedence", "Not Precedence",
            [_make_event("A", 0), _make_event("B", 1)],
            "precedence",
        )

    def test_conflict_chain_precedence_family(self):
        self._assert_conflict_pair(
            "Chain Precedence", "Not Chain Precedence",
            [_make_event("A", 0), _make_event("B", 1)],
            "chain_precedence",
        )

    # --- Early detection ---

    def test_conflict_detected_before_target_event(self):
        """Conflict should appear after activation even before any target event."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", _make_event("A", 0))

        conflicts = monitor.get_last_conflicts("t")
        self.assertTrue(conflicts["Response[A, B] | | |"])
        self.assertTrue(conflicts["Not Response[A, B] | | |"])

    def test_no_conflict_without_activation(self):
        """Without any activation, no conflict should be detected."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", _make_event("B", 0))

        conflicts = monitor.get_last_conflicts("t")
        self.assertFalse(conflicts["Response[A, B] | | |"])
        self.assertFalse(conflicts["Not Response[A, B] | | |"])

    def test_conflict_persists_across_events(self):
        """Once a conflict is detected, it should persist through subsequent events."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        # Event 0: B — no conflict
        monitor.process_event("t", _make_event("B", 0))
        self.assertFalse(monitor.get_last_conflicts("t")["Response[A, B] | | |"])

        # Event 1: A — conflict appears
        monitor.process_event("t", _make_event("A", 1))
        self.assertTrue(monitor.get_last_conflicts("t")["Response[A, B] | | |"])

        # Event 2: B — conflict persists (activation still happened)
        monitor.process_event("t", _make_event("B", 2))
        self.assertTrue(monitor.get_last_conflicts("t")["Response[A, B] | | |"])

        # Event 3: C — conflict still persists
        monitor.process_event("t", _make_event("C", 3))
        self.assertTrue(monitor.get_last_conflicts("t")["Response[A, B] | | |"])

    def test_conflict_data_condition_gates_activation(self):
        """Data condition must hold for activation — if not, no conflict."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] |A.tier is gold | |",
            "Not Response[A, B] |A.tier is gold | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        # Non-matching: no conflict
        monitor.process_event("t", _make_event("A", 0, tier="silver"))
        conflicts = monitor.get_last_conflicts("t")
        self.assertFalse(conflicts["Response[A, B] |A.tier is gold | |"])

        # Matching: conflict
        monitor.process_event("t", _make_event("A", 1, tier="gold"))
        conflicts = monitor.get_last_conflicts("t")
        self.assertTrue(conflicts["Response[A, B] |A.tier is gold | |"])

    def test_multiple_families_simultaneous(self):
        """Multiple obligation families conflict simultaneously.

        Note: Z3's unsat core is subset-minimal — once one contradictory pair
        proves unsatisfiability, additional contradictory families may or may
        not be included. We test each family in isolation (guaranteed) and
        here verify that at least one family is detected."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
            "Chain Response[A, B] | | |",
            "Not Chain Response[A, B] | | |",
            "Responded Existence[A, B] | | |",
            "Not Responded Existence[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", _make_event("A", 0))

        conflicts = monitor.get_last_conflicts("t")
        explanations = monitor.get_last_conflict_explanations("t")

        # At least some constraints must be flagged as conflicts
        conflicting_keys = [k for k, v in conflicts.items() if v]
        self.assertGreaterEqual(len(conflicting_keys), 2,
                                "At least one contradictory pair must be detected")

        # Check that at least one family is present in explanations
        families_found = set()
        for key, expl in explanations.items():
            if expl is not None:
                families_found.add(expl["obligation_family"])

        self.assertGreaterEqual(len(families_found), 1,
                                "At least one obligation family must be identified")

        # Verify the detected families are valid obligation families
        valid_families = {"response", "chain_response", "responded_existence",
                          "precedence", "chain_precedence"}
        for f in families_found:
            self.assertIn(f, valid_families)

    def test_explanation_schema_completeness(self):
        """Every explanation payload must have a stable set of keys."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", _make_event("A", 0))

        expected_keys = {
            "constraint_index",
            "obligation_family",
            "activities",
            "polarity",
            "unsat_core_labels",
            "unsat_core_constraint_indices",
            "core_constraint_indices",
            "contradicting_constraint_indices",
            "unsat_core_constraints",
            "core_constraints",
            "contradicting_constraints",
        }

        for key, expl in monitor.get_last_conflict_explanations("t").items():
            if expl is not None:
                self.assertTrue(
                    expected_keys.issubset(set(expl.keys())),
                    f"Missing keys in explanation for {key}: {expected_keys - set(expl.keys())}",
                )

    def test_unsat_core_is_minimal_for_single_family(self):
        """When only one family conflicts, the unsat core must contain exactly
        the two contradicting constraints."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", _make_event("A", 0))

        expl = monitor.get_last_conflict_explanations("t")["Response[A, B] | | |"]
        assert expl is not None

        # Exactly 2 constraints in the core
        self.assertEqual(len(expl["unsat_core_constraint_indices"]), 2)
        self.assertIn("Response[A, B] | | |", expl["unsat_core_constraints"])
        self.assertIn("Not Response[A, B] | | |", expl["unsat_core_constraints"])

    def test_conflict_via_replay_results_browser(self):
        """Conflict detection works via replay mode and is accessible through
        the results browser at each event index."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        browser = monitor.run(_build_d4py_log([["A", "B"]]))

        # Event 0: A → conflict starts
        event0_conflicts = browser.get_event_conflicts("case_0", 0)
        self.assertTrue(event0_conflicts["Response[A, B] | | |"])

        event0_expl = browser.get_event_conflict_explanations("case_0", 0)
        self.assertIsNotNone(event0_expl["Response[A, B] | | |"])

        # Event 1: B → conflict persists
        event1_conflicts = browser.get_event_conflicts("case_0", 1)
        self.assertTrue(event1_conflicts["Response[A, B] | | |"])

    def test_no_conflict_for_non_opposing_templates(self):
        """Two constraints of the same polarity should not conflict."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "activity C",
            "Response[A, B] | | |",
            "Response[A, C] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", _make_event("A", 0))

        conflicts = monitor.get_last_conflicts("t")
        self.assertFalse(conflicts["Response[A, B] | | |"])
        self.assertFalse(conflicts["Response[A, C] | | |"])


# ============================================================================
# Phase 5: Streaming-Specific Tests
# ============================================================================


class TestZ3StreamingBehavior(unittest.TestCase):
    """Streaming-mode tests: event-by-event state evolution, trace
    independence, finalize semantics, and timeline consistency."""

    def test_state_evolution_response(self):
        """Track state evolution of Response[A, B] through streaming events."""
        model = _build_model("activity A\nactivity B\nResponse[A, B] | | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        key = "Response[A, B] | | |"

        # Event 0: A → POSSIBLY_VIOLATED
        state0 = monitor.process_event("t", _make_event("A", 0))
        self.assertEqual(state0[key].state, TraceState.POSSIBLY_VIOLATED)

        # Event 1: B → POSSIBLY_SATISFIED
        state1 = monitor.process_event("t", _make_event("B", 1))
        self.assertEqual(state1[key].state, TraceState.POSSIBLY_SATISFIED)

        # Finalize → SATISFIED
        final = monitor.finalize_trace("t")
        self.assertEqual(final[key].state, TraceState.SATISFIED)

    def test_state_evolution_existence(self):
        """Existence2[A]: need at least 2 occurrences."""
        model = _build_model("activity A\nExistence2[A] | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        key = "Existence2[A] | |"

        # 1 A → POSSIBLY_VIOLATED
        s1 = monitor.process_event("t", _make_event("A", 0))
        self.assertEqual(s1[key].state, TraceState.POSSIBLY_VIOLATED)

        # 2 A's → SATISFIED (even as prefix, Existence with count met is SATISFIED)
        s2 = monitor.process_event("t", _make_event("A", 1))
        self.assertEqual(s2[key].state, TraceState.SATISFIED)

    def test_multiple_traces_independent(self):
        """Two traces processed in interleaved fashion remain independent."""
        model = _build_model("activity A\nactivity B\nResponse[A, B] | | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        key = "Response[A, B] | | |"

        # trace1: A
        monitor.process_event("t1", _make_event("A", 0))
        # trace2: B (no activation)
        monitor.process_event("t2", _make_event("B", 0))

        # Finalize trace2 first — should be vacuously handled
        f2 = monitor.finalize_trace("t2")

        # Finalize trace1 — A without B → VIOLATED
        f1 = monitor.finalize_trace("t1")
        self.assertEqual(f1[key].state, TraceState.VIOLATED)

    def test_finalize_converts_prefix_to_final_states(self):
        """POSSIBLY_VIOLATED becomes VIOLATED, POSSIBLY_SATISFIED becomes SATISFIED."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Absence2[A] | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        # After A: Response is POSSIBLY_VIOLATED, Absence2 is POSSIBLY_SATISFIED
        states = monitor.process_event("t", _make_event("A", 0))
        self.assertEqual(states["Response[A, B] | | |"].state, TraceState.POSSIBLY_VIOLATED)
        self.assertEqual(states["Absence2[A] | |"].state, TraceState.POSSIBLY_SATISFIED)

        # Finalize: Response → VIOLATED, Absence2 → SATISFIED
        final = monitor.finalize_trace("t")
        self.assertEqual(final["Response[A, B] | | |"].state, TraceState.VIOLATED)
        self.assertEqual(final["Absence2[A] | |"].state, TraceState.SATISFIED)

    def test_conflict_timeline_via_results_browser(self):
        """Stream events, then build browser and verify conflict timeline per-event."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        # Event 0: B (no activation)
        monitor.process_event("t", _make_event("B", 0))
        # Event 1: A (activation → conflict)
        monitor.process_event("t", _make_event("A", 1))
        # Event 2: B
        monitor.process_event("t", _make_event("B", 2))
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
        model = _build_model("activity A\nExistence[A] | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        # Process a non-matching event then finalize.
        monitor.process_event("t", _make_event("B", 0))
        final = monitor.finalize_trace("t")
        # Existence1[A] with no A → VIOLATED (key includes cardinality)
        self.assertEqual(final["Existence1[A] | |"].state, TraceState.VIOLATED)

    def test_replay_vs_streaming_identical_states(self):
        """Same trace via replay and streaming must produce identical states at each event."""
        model = _build_model("\n".join([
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


# ============================================================================
# Phase 6: Edge Cases & Robustness
# ============================================================================


class TestZ3EdgeCases(unittest.TestCase):
    """Edge cases: single-event traces, self-loops, unmatched activities,
    large traces, vacuity, RUM preprocessing."""

    def test_single_event_trace_unary(self):
        """Single event against all unary templates."""
        model = _build_model("\n".join([
            "activity A",
            "Existence[A] | |",
            "Absence2[A] | |",
            "Exactly1[A] | |",
            "Init[A] | |",
            "End[A] | |",
        ]))
        results = _z3_evaluate(model, ["A"], completed=True)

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
        model = _build_model("activity A\nResponse[A, A] | | |")
        result_two = _z3_evaluate(model, ["A", "A"], completed=True)[0]
        self.assertEqual(result_two.state, TraceState.SATISFIED)

    def test_self_loop_response_prefix(self):
        """Response[A, A] prefix: A, A — all activations fulfilled → POSSIBLY_SATISFIED."""
        model = _build_model("activity A\nResponse[A, A] | | |")
        result = _z3_evaluate(model, ["A", "A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_no_matching_activities_binary(self):
        """Trace has no events matching any constraint activity."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "activity C",
            "Response[A, B] | | |",
            "Precedence[A, B] | | |",
        ]))
        results = _z3_evaluate(model, ["C", "C", "C"], completed=True)
        # No activation → vacuity=False → VIOLATED (vacuity zero state)
        for r in results:
            self.assertEqual(r.state, TraceState.VIOLATED)

    def test_no_matching_activities_binary_prefix(self):
        model = _build_model("activity A\nactivity B\nactivity C\nResponse[A, B] | | |")
        result = _z3_evaluate(model, ["C"], completed=False)[0]
        # No activation + not completed → POSSIBLY_VIOLATED
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    def test_large_trace(self):
        """Ensure 200-event trace doesn't crash and produces correct final state."""
        model = _build_model("activity A\nactivity B\nResponse[A, B] | | |")
        # Pattern: A, B repeated 100 times
        trace = []
        for _ in range(100):
            trace.extend(["A", "B"])
        result = _z3_evaluate(model, trace, completed=True)[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_large_trace_unfulfilled(self):
        """200 events ending with unfulfilled activation."""
        model = _build_model("activity A\nactivity B\nResponse[A, B] | | |")
        trace = []
        for _ in range(99):
            trace.extend(["A", "B"])
        trace.append("A")  # Final unfulfilled activation
        result = _z3_evaluate(model, trace, completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_vacuity_true_vs_false(self):
        """With vacuity=True, no activation → SATISFIED; with vacuity=False → VIOLATED."""
        model = _build_model("activity A\nactivity B\nactivity C\nResponse[A, B] | | |")
        trace = [_make_event("C", 0)]

        backend_vac = Z3RuntimeBackend(consider_vacuity=True)
        result_vac = backend_vac.evaluate_trace(trace, model, "concept:name", True)[0]

        backend_novac = Z3RuntimeBackend(consider_vacuity=False)
        result_novac = backend_novac.evaluate_trace(trace, model, "concept:name", True)[0]

        self.assertEqual(result_vac.state, TraceState.SATISFIED)
        self.assertEqual(result_novac.state, TraceState.VIOLATED)

    def test_vacuity_true_prefix(self):
        """With vacuity=True and no activation on prefix → POSSIBLY_SATISFIED."""
        model = _build_model("activity A\nactivity B\nactivity C\nResponse[A, B] | | |")
        trace = [_make_event("C", 0)]

        backend_vac = Z3RuntimeBackend(consider_vacuity=True)
        result = backend_vac.evaluate_trace(trace, model, "concept:name", False)[0]

        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_rum_preprocessing_with_z3_backend(self):
        """Not Succession → Not Response via RUM preprocessing, then Z3 evaluates correctly."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Not Succession[A, B] | | |",
        ]))

        monitor = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="z3", rum_preprocessing=True,
        )
        # A then B → the normalized Not Response[A, B] should be violated
        monitor.process_event("t", _make_event("A", 0))
        monitor.process_event("t", _make_event("B", 1))
        final = monitor.finalize_trace("t")

        # The display key is the original constraint string
        key = "Not Succession[A, B] | | |"
        self.assertEqual(final[key].state, TraceState.VIOLATED)

    def test_rum_preprocessing_conflict_uses_original_strings(self):
        """Conflict explanations after RUM preprocessing should reference
        original constraint strings, not the normalized ones."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Succession[A, B] | | |",
        ]))

        monitor = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="z3", rum_preprocessing=True,
        )
        monitor.process_event("t", _make_event("A", 0))

        explanations = monitor.get_last_conflict_explanations("t")
        resp_expl = explanations["Response[A, B] | | |"]
        self.assertIsNotNone(resp_expl)
        assert resp_expl is not None
        self.assertIn("Not Succession[A, B] | | |", resp_expl["contradicting_constraints"])

    def test_init_end_combined(self):
        """Init[A] + End[B] on traces with various patterns."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Init[A] | |",
            "End[B] | |",
        ]))

        # [A, B] → both satisfied
        r1 = _z3_evaluate(model, ["A", "B"])
        self.assertEqual(r1[0].state, TraceState.SATISFIED)
        self.assertEqual(r1[1].state, TraceState.SATISFIED)

        # [B, A] → both violated
        r2 = _z3_evaluate(model, ["B", "A"])
        self.assertEqual(r2[0].state, TraceState.VIOLATED)
        self.assertEqual(r2[1].state, TraceState.VIOLATED)

        # [A] → Init satisfied, End violated
        r3 = _z3_evaluate(model, ["A"])
        self.assertEqual(r3[0].state, TraceState.SATISFIED)
        self.assertEqual(r3[1].state, TraceState.VIOLATED)

    def test_chain_response_and_chain_precedence_combined(self):
        """Chain Response[A, B] + Chain Precedence[A, B]: both require A immediately before B."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "Chain Response[A, B] | | |",
            "Chain Precedence[A, B] | | |",
        ]))

        # [A, B] → both satisfied
        r1 = _z3_evaluate(model, ["A", "B"])
        self.assertEqual(r1[0].state, TraceState.SATISFIED)
        self.assertEqual(r1[1].state, TraceState.SATISFIED)

        # [A, C, B] → Chain Response violated, Chain Precedence violated
        r2 = _z3_evaluate(model, ["A", "C", "B"])
        self.assertEqual(r2[0].state, TraceState.VIOLATED)
        self.assertEqual(r2[1].state, TraceState.VIOLATED)

    def test_multiple_constraints_same_template(self):
        """Multiple Response constraints on different activity pairs."""
        model = _build_model("\n".join([
            "activity A",
            "activity B",
            "activity C",
            "Response[A, B] | | |",
            "Response[A, C] | | |",
        ]))

        # [A, B] → first satisfied, second violated (no C)
        r = _z3_evaluate(model, ["A", "B"])
        self.assertEqual(r[0].state, TraceState.SATISFIED)
        self.assertEqual(r[1].state, TraceState.VIOLATED)

    def test_z3_backend_missing_z3_raises(self):
        """If z3-solver is not installed, constructing the backend should raise."""
        # We can't actually test this easily without uninstalling z3, but we
        # verify the import guard exists by checking the error type.
        # This is a design validation test — skip if z3 is available.
        try:
            import z3  # noqa: F401
            self.skipTest("z3-solver is installed; cannot test missing-z3 guard")
        except ImportError:
            with self.assertRaises(RuntimeError):
                Z3RuntimeBackend()

    def test_unsupported_backend_raises(self):
        """Unknown backend string should raise RuntimeError."""
        model = _build_model("activity A\nExistence[A] | |")
        with self.assertRaises(RuntimeError):
            MPDeclareRuntimeMonitor(model, backend="unknown")

    def test_finalize_unknown_trace_raises(self):
        model = _build_model("activity A\nExistence[A] | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        with self.assertRaises(RuntimeError):
            monitor.finalize_trace("nonexistent")

    def test_process_event_after_finalize_raises(self):
        model = _build_model("activity A\nExistence[A] | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", _make_event("A", 0))
        monitor.finalize_trace("t")
        with self.assertRaises(RuntimeError):
            monitor.process_event("t", _make_event("A", 1))

    def test_results_browser_out_of_bounds_raises(self):
        model = _build_model("activity A\nExistence[A] | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", _make_event("A", 0))
        browser = monitor.get_results_browser()
        with self.assertRaises(RuntimeError):
            browser.get_event_conflict_explanations("t", 5)

    def test_get_metric_frame_returns_dataframe(self):
        """The results browser can produce a pandas DataFrame."""
        model = _build_model("activity A\nactivity B\nResponse[A, B] | | |")
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        browser = monitor.run(_build_d4py_log([["A", "B"]]))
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
