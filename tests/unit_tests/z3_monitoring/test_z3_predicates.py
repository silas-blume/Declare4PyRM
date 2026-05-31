"""Z3 predicate injection tests.

Tests that user-defined predicates loaded from external files work correctly
with the Z3 runtime monitoring backend across streaming, replay, conflict
detection, and parity with the Python backend.
"""

from __future__ import annotations

import os
import tempfile
import unittest

from Declare4Py.ProcessMiningTasks.Monitoring.MPDeclareRuntimeMonitor import MPDeclareRuntimeMonitor
from Declare4Py.ProcessMiningTasks.Monitoring.Z3RuntimeBackend import Z3RuntimeBackend
from Declare4Py.Utils.Declare.TraceStates import TraceState

from tests.unit_tests.z3_monitoring.helpers import build_d4py_log_from_events, build_model, make_event


def _write_predicate_file(content: str) -> str:
    """Write predicate content to a temp file and return its path."""
    fd, path = tempfile.mkstemp(suffix="_predicates.py")
    os.close(fd)
    with open(path, "w") as f:
        f.write(content)
    return path


class TestZ3PredicateInjection(unittest.TestCase):
    """Tests for predicate injection with the Z3 runtime monitoring backend."""

    def setUp(self):
        self._temp_files: list[str] = []

    def tearDown(self):
        for path in self._temp_files:
            if os.path.exists(path):
                os.unlink(path)

    def _predicate_file(self, content: str) -> str:
        path = _write_predicate_file(content)
        self._temp_files.append(path)
        return path

    # --- Basic predicate gating ---

    def test_predicate_gates_activation(self):
        """Activation condition using a predicate: only matching events activate."""
        pred_path = self._predicate_file('def isGold(val):\n    return val == "gold"\n')
        model = build_model('activity A\nactivity B\nResponse[A, B] | isGold(A.tier) | |')

        monitor = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="z3", predicate_file_path=pred_path,
        )

        # Silver A: no activation → vacuity zero → POSSIBLY_VIOLATED
        s1 = monitor.process_event("t_silver", make_event("A", 0, tier="silver"))
        key = model.serialized_constraints[0]
        self.assertEqual(s1[key].state, TraceState.POSSIBLY_VIOLATED)

        # Finalize silver: no activation → VIOLATED (vacuity=False)
        f_silver = monitor.finalize_trace("t_silver")
        self.assertEqual(f_silver[key].state, TraceState.VIOLATED)

        # Gold A: activation → POSSIBLY_VIOLATED (pending, B could still arrive)
        s2 = monitor.process_event("t_gold", make_event("A", 0, tier="gold"))
        self.assertEqual(s2[key].state, TraceState.POSSIBLY_VIOLATED)

        # Gold A → B: fulfilled → POSSIBLY_SATISFIED
        s3 = monitor.process_event("t_gold", make_event("B", 1))
        self.assertEqual(s3[key].state, TraceState.POSSIBLY_SATISFIED)

        # Finalize gold: → SATISFIED
        f_gold = monitor.finalize_trace("t_gold")
        self.assertEqual(f_gold[key].state, TraceState.SATISFIED)

    def test_predicate_with_multiple_args(self):
        """Predicate that takes two arguments (cross-scope condition)."""
        pred_path = self._predicate_file(
            'def same_dept(a_dept, t_dept):\n    return a_dept == t_dept\n'
        )
        model = build_model(
            'activity A\nactivity B\n'
            'Response[A, B] | | same_dept(A.dept, T.dept) |'
        )

        monitor = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="z3", predicate_file_path=pred_path,
        )
        key = model.serialized_constraints[0]

        # A activates, B with same dept fulfills
        monitor.process_event("t1", make_event("A", 0, dept="sales"))
        s1 = monitor.process_event("t1", make_event("B", 1, dept="sales"))
        self.assertEqual(s1[key].state, TraceState.POSSIBLY_SATISFIED)

        # A activates, B with different dept does NOT fulfill
        monitor.process_event("t2", make_event("A", 0, dept="sales"))
        monitor.process_event("t2", make_event("B", 1, dept="hr"))
        f2 = monitor.finalize_trace("t2")
        self.assertEqual(f2[key].state, TraceState.VIOLATED)

    # --- Predicate with streaming ---

    def test_predicate_streaming_state_evolution(self):
        """Track state evolution with predicates in streaming mode."""
        pred_path = self._predicate_file('def isHigh(val):\n    return val > 100\n')
        model = build_model('activity A\nactivity B\nResponse[A, B] | isHigh(A.amount) | |')

        monitor = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="z3", predicate_file_path=pred_path,
        )
        key = model.serialized_constraints[0]

        # Low amount A: predicate doesn't match → no activation
        s0 = monitor.process_event("t", make_event("A", 0, amount=50))
        self.assertEqual(s0[key].state, TraceState.POSSIBLY_VIOLATED)

        # High amount A: predicate matches → activation
        s1 = monitor.process_event("t", make_event("A", 1, amount=200))
        self.assertEqual(s1[key].state, TraceState.POSSIBLY_VIOLATED)

        # B fulfills
        s2 = monitor.process_event("t", make_event("B", 2))
        self.assertEqual(s2[key].state, TraceState.POSSIBLY_SATISFIED)

        f = monitor.finalize_trace("t")
        self.assertEqual(f[key].state, TraceState.SATISFIED)

    # --- Predicate with conflict detection ---

    def test_predicate_gates_conflict_detection(self):
        """Predicate must match for conflict to be detected."""
        pred_path = self._predicate_file('def isVIP(val):\n    return val == "vip"\n')
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | isVIP(A.level) | |",
            "Not Response[A, B] | isVIP(A.level) | |",
        ]))

        monitor = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="z3", predicate_file_path=pred_path,
        )

        # Non-VIP: no activation → no conflict
        monitor.process_event("t", make_event("A", 0, level="standard"))
        conflicts = monitor.get_last_conflicts("t")
        for v in conflicts.values():
            self.assertFalse(v)

        # VIP: activation → conflict
        monitor.process_event("t", make_event("A", 1, level="vip"))
        conflicts = monitor.get_last_conflicts("t")
        resp_key = "Response[A, B] | isVIP(A.level) | |"
        not_resp_key = "Not Response[A, B] | isVIP(A.level) | |"
        self.assertTrue(conflicts[resp_key])
        self.assertTrue(conflicts[not_resp_key])

    def test_predicate_conflict_explanations_have_correct_keys(self):
        """Conflict explanations with predicate constraints include correct constraint strings."""
        pred_path = self._predicate_file('def isActive(val):\n    return val == True\n')
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | isActive(A.flag) | |",
            "Not Response[A, B] | isActive(A.flag) | |",
        ]))

        monitor = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="z3", predicate_file_path=pred_path,
        )
        monitor.process_event("t", make_event("A", 0, flag=True))

        explanations = monitor.get_last_conflict_explanations("t")
        resp_key = "Response[A, B] | isActive(A.flag) | |"
        expl = explanations[resp_key]
        self.assertIsNotNone(expl)
        assert expl is not None
        self.assertEqual(expl["obligation_family"], "response")
        self.assertIn("Not Response[A, B] | isActive(A.flag) | |", expl["contradicting_constraints"])

    # --- Predicate parity: Z3 vs Python ---

    def test_predicate_parity_z3_vs_python(self):
        """Z3 and Python backends produce identical results with predicates."""
        pred_path = self._predicate_file('def isUrgent(val):\n    return val == "urgent"\n')
        model = build_model(
            'activity A\nactivity B\nResponse[A, B] | isUrgent(A.priority) | |'
        )

        traces_data = [
            [{"concept:name": "A", "priority": "urgent"}, {"concept:name": "B"}],
            [{"concept:name": "A", "priority": "low"}, {"concept:name": "B"}],
            [{"concept:name": "A", "priority": "urgent"}],
        ]
        event_log = build_d4py_log_from_events(traces_data)

        py_mon = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="python", predicate_file_path=pred_path,
        )
        z3_mon = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="z3", predicate_file_path=pred_path,
        )

        py_res = py_mon.run(event_log)
        z3_res = z3_mon.run(event_log)

        for tid in ["case_0", "case_1", "case_2"]:
            py_tl = py_res.get_trace_timeline(tid)
            for eidx in range(len(py_tl)):
                self.assertEqual(
                    py_res.get_event_states(tid, eidx),
                    z3_res.get_event_states(tid, eidx),
                    f"Predicate parity mismatch at {tid}, event {eidx}",
                )

    def test_predicate_parity_negative_template(self):
        """Parity for Not Response with predicates."""
        pred_path = self._predicate_file('def isBlocked(val):\n    return val == "blocked"\n')
        model = build_model(
            'activity A\nactivity B\nNot Response[A, B] | isBlocked(A.status) | |'
        )

        traces_data = [
            [{"concept:name": "A", "status": "blocked"}, {"concept:name": "B"}],
            [{"concept:name": "A", "status": "active"}, {"concept:name": "B"}],
            [{"concept:name": "A", "status": "blocked"}],
        ]
        event_log = build_d4py_log_from_events(traces_data)

        py_mon = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="python", predicate_file_path=pred_path,
        )
        z3_mon = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="z3", predicate_file_path=pred_path,
        )

        py_res = py_mon.run(event_log)
        z3_res = z3_mon.run(event_log)

        for tid in ["case_0", "case_1", "case_2"]:
            py_tl = py_res.get_trace_timeline(tid)
            for eidx in range(len(py_tl)):
                self.assertEqual(
                    py_res.get_event_states(tid, eidx),
                    z3_res.get_event_states(tid, eidx),
                    f"Not Response predicate parity mismatch at {tid}, event {eidx}",
                )

    # --- Replay with predicates ---

    def test_predicate_replay_mode(self):
        """Replay mode with predicates produces correct results via browser."""
        pred_path = self._predicate_file('def isGold(val):\n    return val == "gold"\n')
        model = build_model('activity A\nactivity B\nResponse[A, B] | isGold(A.tier) | |')

        traces_data = [
            [{"concept:name": "A", "tier": "gold"}, {"concept:name": "B"}],
            [{"concept:name": "A", "tier": "silver"}, {"concept:name": "B"}],
        ]
        event_log = build_d4py_log_from_events(traces_data)

        monitor = MPDeclareRuntimeMonitor(
            model, consider_vacuity=False, backend="z3", predicate_file_path=pred_path,
        )
        browser = monitor.run(event_log)

        key = model.serialized_constraints[0]

        # Gold trace: A activates, B fulfills → final SATISFIED
        gold_final = browser.get_event_states("case_0", 1)
        self.assertEqual(gold_final[key], TraceState.SATISFIED)

        # Silver trace: A doesn't match predicate → no activation → VIOLATED (vacuity=False)
        silver_final = browser.get_event_states("case_1", 1)
        self.assertEqual(silver_final[key], TraceState.VIOLATED)

    # --- Invalid predicate file ---

    def test_invalid_predicate_file_raises(self):
        """Non-existent predicate file should raise."""
        model = build_model('activity A\nactivity B\nResponse[A, B] | myFunc(A.x) | |')
        with self.assertRaises(RuntimeError):
            MPDeclareRuntimeMonitor(
                model, consider_vacuity=False, backend="z3",
                predicate_file_path="/nonexistent/predicates.py",
            )


if __name__ == "__main__":
    unittest.main()
