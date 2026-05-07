from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest

from pm4py.objects.log.obj import Event, EventLog, Trace

from Declare4Py.D4PyEventLog import D4PyEventLog
from Declare4Py.ProcessMiningTasks.Monitoring.MPDeclareRuntimeMonitor import MPDeclareRuntimeMonitor
from Declare4Py.ProcessModels.DeclareModel import DeclareModel
from Declare4Py.Utils.Declare.Checkers import ConstraintChecker
from Declare4Py.Utils.Declare.TraceStates import TraceState


class CorrelationConditionPlacementTests(unittest.TestCase):

    @staticmethod
    def _build_model(model_text: str) -> DeclareModel:
        model = DeclareModel()
        model.parse_from_string(model_text)
        return model

    @staticmethod
    def _build_d4py_log_from_events(traces: list[list[dict]]) -> D4PyEventLog:
        log = EventLog()
        log._properties["pm4py:param:timestamp_key"] = "time:timestamp"
        log._properties["pm4py:param:activity_key"] = "concept:name"

        start = datetime(2024, 1, 1, tzinfo=timezone.utc)
        for trace_idx, event_dicts in enumerate(traces):
            trace = Trace()
            trace.attributes["case:concept:name"] = f"case_{trace_idx}"
            trace.attributes["concept:name"] = f"case_{trace_idx}"

            for event_idx, event_values in enumerate(event_dicts):
                event = Event()
                for key, value in event_values.items():
                    event[key] = value
                if "time:timestamp" not in event:
                    event["time:timestamp"] = start + timedelta(seconds=event_idx)
                trace.append(event)

            log.append(trace)

        return D4PyEventLog(log=log)

    def test_precedence_and_not_response_with_correlation_condition(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Precedence[A, B] | | A.a = T.a |",
                "NotResponse[A, B] | | A.a = T.a |",
            ])
        )

        event_traces = [
            [
                {"concept:name": "A", "a": 1},
                {"concept:name": "B", "a": 1},
            ],
            [
                {"concept:name": "A", "a": 1},
                {"concept:name": "B", "a": 2},
            ],
        ]

        python_results = MPDeclareRuntimeMonitor(
            model,
            consider_vacuity=False,
            backend="python",
        ).run(self._build_d4py_log_from_events(event_traces))
        z3_results = MPDeclareRuntimeMonitor(
            model,
            consider_vacuity=False,
            backend="z3",
        ).run(self._build_d4py_log_from_events(event_traces))

        for trace_id in ["case_0", "case_1"]:
            self.assertEqual(
                python_results.get_event_states(trace_id, 1),
                z3_results.get_event_states(trace_id, 1),
            )

        self.assertEqual(
            python_results.get_event_states("case_0", 1)["Precedence[A, B] | | A.a = T.a |"],
            TraceState.SATISFIED.value,
        )
        self.assertEqual(
            python_results.get_event_states("case_1", 1)["Precedence[A, B] | | A.a = T.a |"],
            TraceState.VIOLATED.value,
        )
        self.assertEqual(
            python_results.get_event_states("case_0", 1)["Not Response[A, B] | | A.a = T.a |"],
            TraceState.VIOLATED.value,
        )
        self.assertEqual(
            python_results.get_event_states("case_1", 1)["Not Response[A, B] | | A.a = T.a |"],
            TraceState.SATISFIED.value,
        )

    def test_precedence_cross_scope_in_activation_is_invalid(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Precedence[A, B] | A.a = T.a | |",
            ])
        )

        trace = [
            {
                "concept:name": "A",
                "a": 1,
                "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc),
            },
            {
                "concept:name": "B",
                "a": 1,
                "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=1),
            },
        ]

        with self.assertRaises(TypeError):
            ConstraintChecker().check_trace_conformance(
                trace,
                model,
                consider_vacuity=False,
                concept_name="concept:name",
                completed=True,
            )


if __name__ == "__main__":
    unittest.main()
