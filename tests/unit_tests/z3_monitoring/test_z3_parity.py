"""Z3 vs Python backend parity tests.

All natively dispatched Z3 templates must produce the same trace states
as the Python ConstraintChecker on identical inputs.
"""

from __future__ import annotations

import unittest

from Declare4Py.ProcessMiningTasks.Monitoring.MPDeclareRuntimeMonitor import MPDeclareRuntimeMonitor
from Declare4Py.ProcessModels.DeclareModel import DeclareModel
from Declare4Py.Utils.Declare.TraceStates import TraceState

from tests.unit_tests.z3_monitoring.helpers import (
    build_d4py_log,
    build_d4py_log_from_events,
    build_model,
)


class TestZ3PythonParity(unittest.TestCase):
    """Comprehensive parity tests: all natively dispatched Z3 templates
    must produce the same trace states as the Python ConstraintChecker."""

    def _assert_all_states_match(self, model: DeclareModel, traces: list[list[str]]):
        event_log = build_d4py_log(traces)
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
        model = build_model("\n".join([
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
        model = build_model("\n".join([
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
        event_log = build_d4py_log_from_events(traces_data)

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
        model = build_model("\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | |T.value > 10 |",
        ]))

        traces_data = [
            [{"concept:name": "A"}, {"concept:name": "B", "value": 20}],
            [{"concept:name": "A"}, {"concept:name": "B", "value": 5}],
        ]
        event_log = build_d4py_log_from_events(traces_data)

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


if __name__ == "__main__":
    unittest.main()
