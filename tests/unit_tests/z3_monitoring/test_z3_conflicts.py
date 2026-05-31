"""Z3-based early conflict detection tests.

Tests obligation families, explanation payloads, polarity, data-condition
gating, multi-family conflicts, and persistence across events.
"""

from __future__ import annotations

import unittest

from Declare4Py.ProcessMiningTasks.Monitoring.MPDeclareRuntimeMonitor import MPDeclareRuntimeMonitor
from Declare4Py.Utils.Declare.TraceStates import TraceState

from tests.unit_tests.z3_monitoring.helpers import build_d4py_log, build_model, make_event


class TestZ3EarlyConflictDetection(unittest.TestCase):
    """Z3-based semantic conflict detection: obligation families, explanation
    payloads, polarity, data-condition gating, and multi-family conflicts."""

    # --- Per-family conflict tests ---

    def _assert_conflict_pair(self, positive_template: str, negative_template: str,
                              activation_events: list[dict],
                              obligation_family: str):
        """Generic helper: two contradicting constraints should produce a
        conflict after the activation events are streamed."""
        model = build_model("\n".join([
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
            [make_event("A", 0)],
            "response",
        )

    def test_conflict_chain_response_family(self):
        self._assert_conflict_pair(
            "Chain Response", "Not Chain Response",
            [make_event("A", 0)],
            "chain_response",
        )

    def test_conflict_responded_existence_family(self):
        self._assert_conflict_pair(
            "Responded Existence", "Not Responded Existence",
            [make_event("A", 0)],
            "responded_existence",
        )

    def test_conflict_precedence_family(self):
        # Precedence is activated by B (the target), so we need both A and B.
        self._assert_conflict_pair(
            "Precedence", "Not Precedence",
            [make_event("A", 0), make_event("B", 1)],
            "precedence",
        )

    def test_conflict_chain_precedence_family(self):
        self._assert_conflict_pair(
            "Chain Precedence", "Not Chain Precedence",
            [make_event("A", 0), make_event("B", 1)],
            "chain_precedence",
        )

    # --- Early detection ---

    def test_conflict_detected_before_target_event(self):
        """Conflict should appear after activation even before any target event."""
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", make_event("A", 0))

        conflicts = monitor.get_last_conflicts("t")
        self.assertTrue(conflicts["Response[A, B] | | |"])
        self.assertTrue(conflicts["Not Response[A, B] | | |"])

    def test_no_conflict_without_activation(self):
        """Without any activation, no conflict should be detected."""
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", make_event("B", 0))

        conflicts = monitor.get_last_conflicts("t")
        self.assertFalse(conflicts["Response[A, B] | | |"])
        self.assertFalse(conflicts["Not Response[A, B] | | |"])

    def test_conflict_persists_across_events(self):
        """Once a conflict is detected, it should persist through subsequent events."""
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        # Event 0: B — no conflict
        monitor.process_event("t", make_event("B", 0))
        self.assertFalse(monitor.get_last_conflicts("t")["Response[A, B] | | |"])

        # Event 1: A — conflict appears
        monitor.process_event("t", make_event("A", 1))
        self.assertTrue(monitor.get_last_conflicts("t")["Response[A, B] | | |"])

        # Event 2: B — conflict persists (activation still happened)
        monitor.process_event("t", make_event("B", 2))
        self.assertTrue(monitor.get_last_conflicts("t")["Response[A, B] | | |"])

        # Event 3: C — conflict still persists
        monitor.process_event("t", make_event("C", 3))
        self.assertTrue(monitor.get_last_conflicts("t")["Response[A, B] | | |"])

    def test_conflict_data_condition_gates_activation(self):
        """Data condition must hold for activation — if not, no conflict."""
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] |A.tier is gold | |",
            "Not Response[A, B] |A.tier is gold | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        # Non-matching: no conflict
        monitor.process_event("t", make_event("A", 0, tier="silver"))
        conflicts = monitor.get_last_conflicts("t")
        self.assertFalse(conflicts["Response[A, B] |A.tier is gold | |"])

        # Matching: conflict
        monitor.process_event("t", make_event("A", 1, tier="gold"))
        conflicts = monitor.get_last_conflicts("t")
        self.assertTrue(conflicts["Response[A, B] |A.tier is gold | |"])

    def test_multiple_families_simultaneous(self):
        """Multiple obligation families conflict simultaneously.

        Note: Z3's unsat core is subset-minimal — once one contradictory pair
        proves unsatisfiability, additional contradictory families may or may
        not be included. We test each family in isolation (guaranteed) and
        here verify that at least one family is detected."""
        model = build_model("\n".join([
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
        monitor.process_event("t", make_event("A", 0))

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
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", make_event("A", 0))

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
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", make_event("A", 0))

        expl = monitor.get_last_conflict_explanations("t")["Response[A, B] | | |"]
        assert expl is not None

        # Exactly 2 constraints in the core
        self.assertEqual(len(expl["unsat_core_constraint_indices"]), 2)
        self.assertIn("Response[A, B] | | |", expl["unsat_core_constraints"])
        self.assertIn("Not Response[A, B] | | |", expl["unsat_core_constraints"])

    def test_conflict_via_replay_results_browser(self):
        """Conflict detection works via replay mode and is accessible through
        the results browser at each event index."""
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        browser = monitor.run(build_d4py_log([["A", "B"]]))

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
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "activity C",
            "Response[A, B] | | |",
            "Response[A, C] | | |",
        ]))
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event("t", make_event("A", 0))

        conflicts = monitor.get_last_conflicts("t")
        self.assertFalse(conflicts["Response[A, B] | | |"])
        self.assertFalse(conflicts["Response[A, C] | | |"])


if __name__ == "__main__":
    unittest.main()
