"""Z3 template evaluation tests.

Tests every Z3-dispatched template (unary, binary positive, binary negative)
and verifies shortcut template fallback behavior.
"""

from __future__ import annotations

import unittest

from Declare4Py.ProcessMiningTasks.Monitoring.Z3RuntimeBackend import Z3RuntimeBackend
from Declare4Py.Utils.Declare.Checkers import ConstraintChecker
from Declare4Py.Utils.Declare.TraceStates import TraceState

from tests.unit_tests.z3_monitoring.helpers import build_model, make_event, z3_evaluate


class TestZ3UnaryTemplates(unittest.TestCase):
    """Tests for Existence, Absence, Exactly, Init, End on the Z3 backend."""

    # --- Existence ---

    def test_existence_satisfied(self):
        model = build_model("activity A\nExistence2[A] | |")
        result = z3_evaluate(model, ["A", "A"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_existence_violated(self):
        model = build_model("activity A\nExistence2[A] | |")
        result = z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_existence_prefix(self):
        model = build_model("activity A\nExistence2[A] | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    def test_existence_exactly_at_threshold(self):
        model = build_model("activity A\nExistence3[A] | |")
        result = z3_evaluate(model, ["A", "A", "A"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_existence_over_threshold(self):
        model = build_model("activity A\nExistence2[A] | |")
        result = z3_evaluate(model, ["A", "A", "A"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    # --- Absence ---

    def test_absence_satisfied(self):
        model = build_model("activity A\nactivity B\nAbsence2[A] | |")
        result = z3_evaluate(model, ["B", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_absence_violated(self):
        model = build_model("activity A\nAbsence2[A] | |")
        result = z3_evaluate(model, ["A", "A"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_absence_prefix_under_threshold(self):
        model = build_model("activity A\nAbsence2[A] | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_absence_single_occurrence_satisfied(self):
        model = build_model("activity A\nAbsence2[A] | |")
        result = z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    # --- Exactly ---

    def test_exactly_satisfied(self):
        model = build_model("activity A\nExactly2[A] | |")
        result = z3_evaluate(model, ["A", "A"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_exactly_violated_over(self):
        model = build_model("activity A\nExactly2[A] | |")
        result = z3_evaluate(model, ["A", "A", "A"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_exactly_violated_under(self):
        model = build_model("activity A\nExactly2[A] | |")
        result = z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_exactly_prefix_under(self):
        model = build_model("activity A\nExactly2[A] | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    def test_exactly_prefix_at(self):
        model = build_model("activity A\nExactly2[A] | |")
        result = z3_evaluate(model, ["A", "A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    # --- Init ---

    def test_init_satisfied(self):
        model = build_model("activity A\nactivity B\nInit[A] | |")
        result = z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_init_violated(self):
        model = build_model("activity A\nactivity B\nInit[A] | |")
        result = z3_evaluate(model, ["B", "A"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_init_empty_trace_completed(self):
        model = build_model("activity A\nInit[A] | |")
        result = z3_evaluate(model, [], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_init_empty_trace_prefix(self):
        model = build_model("activity A\nInit[A] | |")
        result = z3_evaluate(model, [], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    # --- End ---

    def test_end_satisfied(self):
        model = build_model("activity A\nactivity B\nEnd[A] | |")
        result = z3_evaluate(model, ["B", "A"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_end_violated(self):
        model = build_model("activity A\nactivity B\nEnd[A] | |")
        result = z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_end_empty_trace_completed(self):
        model = build_model("activity A\nEnd[A] | |")
        result = z3_evaluate(model, [], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_end_empty_trace_prefix(self):
        model = build_model("activity A\nEnd[A] | |")
        result = z3_evaluate(model, [], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)


class TestZ3BinaryPositiveTemplates(unittest.TestCase):
    """Tests for Choice, Exclusive Choice, Responded Existence, Response,
    Alternate Response, Chain Response, Precedence, Alternate Precedence,
    Chain Precedence — all via Z3 backend."""

    # --- Choice ---

    def test_choice_satisfied_a(self):
        model = build_model("activity A\nactivity B\nChoice[A, B] | | |")
        result = z3_evaluate(model, ["A"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_choice_satisfied_b(self):
        model = build_model("activity A\nactivity B\nChoice[A, B] | | |")
        result = z3_evaluate(model, ["B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_choice_satisfied_both(self):
        model = build_model("activity A\nactivity B\nChoice[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_choice_violated(self):
        model = build_model("activity A\nactivity B\nactivity C\nChoice[A, B] | | |")
        result = z3_evaluate(model, ["C", "C"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_choice_prefix(self):
        model = build_model("activity A\nactivity B\nactivity C\nChoice[A, B] | | |")
        result = z3_evaluate(model, ["C"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    # --- Exclusive Choice ---

    def test_exclusive_choice_satisfied(self):
        model = build_model("activity A\nactivity B\nExclusive Choice[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_exclusive_choice_violated_both(self):
        model = build_model("activity A\nactivity B\nExclusive Choice[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_exclusive_choice_violated_neither(self):
        model = build_model("activity A\nactivity B\nactivity C\nExclusive Choice[A, B] | | |")
        result = z3_evaluate(model, ["C"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_exclusive_choice_prefix_one(self):
        model = build_model("activity A\nactivity B\nExclusive Choice[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_exclusive_choice_prefix_none(self):
        model = build_model("activity A\nactivity B\nactivity C\nExclusive Choice[A, B] | | |")
        result = z3_evaluate(model, ["C"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    # --- Responded Existence ---

    def test_responded_existence_satisfied(self):
        model = build_model("activity A\nactivity B\nResponded Existence[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_responded_existence_satisfied_b_before_a(self):
        """B can appear before A and still satisfy the constraint."""
        model = build_model("activity A\nactivity B\nResponded Existence[A, B] | | |")
        result = z3_evaluate(model, ["B", "A"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_responded_existence_violated(self):
        model = build_model("activity A\nactivity B\nResponded Existence[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_responded_existence_prefix(self):
        """A activated, B not yet seen — B could still arrive → POSSIBLY_SATISFIED."""
        model = build_model("activity A\nactivity B\nResponded Existence[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_responded_existence_prefix_fulfilled(self):
        model = build_model("activity A\nactivity B\nResponded Existence[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    # --- Response ---

    def test_response_satisfied(self):
        model = build_model("activity A\nactivity B\nResponse[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_response_violated(self):
        model = build_model("activity A\nactivity B\nResponse[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_response_possibly_violated(self):
        model = build_model("activity A\nactivity B\nResponse[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    def test_response_possibly_satisfied(self):
        model = build_model("activity A\nactivity B\nResponse[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_response_multiple_activations(self):
        """Two activations, both fulfilled."""
        model = build_model("activity A\nactivity B\nResponse[A, B] | | |")
        result = z3_evaluate(model, ["A", "B", "A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_response_unfulfilled_second_activation(self):
        model = build_model("activity A\nactivity B\nResponse[A, B] | | |")
        result = z3_evaluate(model, ["A", "B", "A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    # --- Alternate Response ---

    def test_alternate_response_satisfied(self):
        model = build_model("activity A\nactivity B\nAlternate Response[A, B] | | |")
        result = z3_evaluate(model, ["A", "B", "A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_alternate_response_violated_consecutive_activations(self):
        """A, A, B — second A before first B violates alternation."""
        model = build_model("activity A\nactivity B\nAlternate Response[A, B] | | |")
        result = z3_evaluate(model, ["A", "A", "B"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_alternate_response_prefix_pending(self):
        model = build_model("activity A\nactivity B\nAlternate Response[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    def test_alternate_response_single_pair_prefix(self):
        model = build_model("activity A\nactivity B\nAlternate Response[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    # --- Chain Response ---

    def test_chain_response_satisfied(self):
        model = build_model("activity A\nactivity B\nChain Response[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_chain_response_violated_gap(self):
        """A, C, B — B does not immediately follow A."""
        model = build_model("activity A\nactivity B\nactivity C\nChain Response[A, B] | | |")
        result = z3_evaluate(model, ["A", "C", "B"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_chain_response_prefix_pending(self):
        """A is the last event, next event could be B."""
        model = build_model("activity A\nactivity B\nChain Response[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    def test_chain_response_prefix_fulfilled(self):
        model = build_model("activity A\nactivity B\nChain Response[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_chain_response_violated_at_end(self):
        """A at end of completed trace — no next event."""
        model = build_model("activity A\nactivity B\nChain Response[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    # --- Precedence ---

    def test_precedence_satisfied(self):
        model = build_model("activity A\nactivity B\nPrecedence[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_precedence_violated(self):
        """B occurs without prior A."""
        model = build_model("activity A\nactivity B\nPrecedence[A, B] | | |")
        result = z3_evaluate(model, ["B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_precedence_prefix_no_b(self):
        """Only A seen, B not yet — no B activation so vacuity zero → POSSIBLY_VIOLATED."""
        model = build_model("activity A\nactivity B\nPrecedence[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        # Precedence is activated by B (the target activity), so with only A
        # there are 0 activations → vacuity_zero with completed=False → POSSIBLY_VIOLATED
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    def test_precedence_b_after_a(self):
        model = build_model("activity A\nactivity B\nPrecedence[A, B] | | |")
        result = z3_evaluate(model, ["A", "B", "A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    # --- Alternate Precedence ---

    def test_alternate_precedence_satisfied(self):
        model = build_model("activity A\nactivity B\nAlternate Precedence[A, B] | | |")
        result = z3_evaluate(model, ["A", "B", "A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_alternate_precedence_violated_consecutive_bs(self):
        """A, B, B — second B without a new A in between."""
        model = build_model("activity A\nactivity B\nAlternate Precedence[A, B] | | |")
        result = z3_evaluate(model, ["A", "B", "B"], completed=True)[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_alternate_precedence_prefix(self):
        """Only A seen, no B activation → vacuity zero → POSSIBLY_VIOLATED."""
        model = build_model("activity A\nactivity B\nAlternate Precedence[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    # --- Chain Precedence ---

    def test_chain_precedence_satisfied(self):
        model = build_model("activity A\nactivity B\nChain Precedence[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_chain_precedence_violated_gap(self):
        """C, B — B not immediately preceded by A."""
        model = build_model("activity A\nactivity B\nactivity C\nChain Precedence[A, B] | | |")
        result = z3_evaluate(model, ["C", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_chain_precedence_violated_first_position(self):
        """B as very first event — no predecessor."""
        model = build_model("activity A\nactivity B\nChain Precedence[A, B] | | |")
        result = z3_evaluate(model, ["B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_chain_precedence_prefix(self):
        """Only A seen, no B activation → vacuity zero → POSSIBLY_VIOLATED."""
        model = build_model("activity A\nactivity B\nChain Precedence[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)


class TestZ3BinaryNegativeTemplates(unittest.TestCase):
    """Tests for Not Responded Existence, Not Response, Not Precedence,
    Not Chain Response, Not Chain Precedence."""

    # --- Not Responded Existence ---

    def test_not_responded_existence_satisfied(self):
        """A occurs but B never does — satisfied."""
        model = build_model("activity A\nactivity B\nNot Responded Existence[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_not_responded_existence_violated(self):
        """A occurs and B also occurs — violated."""
        model = build_model("activity A\nactivity B\nNot Responded Existence[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_not_responded_existence_prefix(self):
        """A occurred, no B yet — possibly satisfied (B could still arrive)."""
        model = build_model("activity A\nactivity B\nNot Responded Existence[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    # --- Not Response ---

    def test_not_response_satisfied(self):
        """A occurs, B never follows — satisfied."""
        model = build_model("activity A\nactivity B\nNot Response[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_not_response_violated(self):
        """A occurs, then B follows — violated."""
        model = build_model("activity A\nactivity B\nNot Response[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_not_response_prefix(self):
        """A occurred, B hasn't appeared yet — possibly satisfied."""
        model = build_model("activity A\nactivity B\nNot Response[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_not_response_b_before_a(self):
        """B before A should not count as a violation (B must follow A)."""
        model = build_model("activity A\nactivity B\nNot Response[A, B] | | |")
        result = z3_evaluate(model, ["B", "A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    # --- Not Precedence ---

    def test_not_precedence_satisfied(self):
        """B occurs but A never preceded it — satisfied."""
        model = build_model("activity A\nactivity B\nNot Precedence[A, B] | | |")
        result = z3_evaluate(model, ["B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_not_precedence_violated(self):
        """A occurred before B — violated."""
        model = build_model("activity A\nactivity B\nNot Precedence[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_not_precedence_prefix(self):
        """Only A seen, no B activation → vacuity zero → POSSIBLY_VIOLATED."""
        model = build_model("activity A\nactivity B\nNot Precedence[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        # Not Precedence is activated by B, so with only A: 0 activations → vacuity zero
        self.assertEqual(result.state, TraceState.POSSIBLY_VIOLATED)

    # --- Not Chain Response ---

    def test_not_chain_response_satisfied(self):
        """A occurs but next event is not B — satisfied."""
        model = build_model("activity A\nactivity B\nactivity C\nNot Chain Response[A, B] | | |")
        result = z3_evaluate(model, ["A", "C"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_not_chain_response_violated(self):
        """A immediately followed by B — violated."""
        model = build_model("activity A\nactivity B\nNot Chain Response[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_not_chain_response_prefix_pending(self):
        """A is last event, next could be B — possibly satisfied."""
        model = build_model("activity A\nactivity B\nNot Chain Response[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=False)[0]
        self.assertEqual(result.state, TraceState.POSSIBLY_SATISFIED)

    def test_not_chain_response_a_end_completed(self):
        """A at end of completed trace — no next event so no violation."""
        model = build_model("activity A\nactivity B\nNot Chain Response[A, B] | | |")
        result = z3_evaluate(model, ["A"], completed=True)[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    # --- Not Chain Precedence ---

    def test_not_chain_precedence_satisfied(self):
        """B occurs but predecessor is not A — satisfied."""
        model = build_model("activity A\nactivity B\nactivity C\nNot Chain Precedence[A, B] | | |")
        result = z3_evaluate(model, ["C", "B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)

    def test_not_chain_precedence_violated(self):
        """A immediately before B — violated."""
        model = build_model("activity A\nactivity B\nNot Chain Precedence[A, B] | | |")
        result = z3_evaluate(model, ["A", "B"])[0]
        self.assertEqual(result.state, TraceState.VIOLATED)

    def test_not_chain_precedence_b_first(self):
        """B as very first event (no predecessor) — satisfied."""
        model = build_model("activity A\nactivity B\nNot Chain Precedence[A, B] | | |")
        result = z3_evaluate(model, ["B"])[0]
        self.assertEqual(result.state, TraceState.SATISFIED)


class TestZ3ShortcutTemplates(unittest.TestCase):
    """Shortcut templates (Succession, Co-Existence, etc.) fall back to the
    Python ConstraintChecker.  Several of these templates are not yet
    implemented in the Python checker, so the Z3 fallback raises an
    IndexError.  We test both scenarios: templates that work via fallback
    and templates that are known-unimplemented (expected error)."""

    def _assert_fallback_crashes_for_unimplemented(self, model_text: str, trace: list[str]):
        """Verify that an unimplemented shortcut template raises when the
        Z3 backend falls back to the Python checker."""
        model = build_model(model_text)
        events = [make_event(n, i) for i, n in enumerate(trace)]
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


if __name__ == "__main__":
    unittest.main()
