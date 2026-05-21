from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import tempfile
import unittest

from pm4py.objects.log.obj import Event, EventLog, Trace

from Declare4Py.D4PyEventLog import D4PyEventLog
from Declare4Py.ProcessMiningTasks.ConformanceChecking.MPDeclareAnalyzer import MPDeclareAnalyzer
from Declare4Py.ProcessMiningTasks.Monitoring.MPDeclareRuntimeMonitor import MPDeclareRuntimeMonitor
from Declare4Py.ProcessModels.DeclareModel import DeclareModel
from Declare4Py.Utils.Declare.TraceStates import TraceState


class PredicateInjectionTests(unittest.TestCase):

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

    @staticmethod
    def _create_predicate_file() -> str:
        fd, path = tempfile.mkstemp(suffix="_predicates.py")
        os.close(fd)

        with open(path, "w", encoding="utf-8") as fh:
            fh.write(
                "def requiresCheck(value):\n"
                "    return isinstance(value, str) and value.startswith('CHK')\n\n"
                "def same_ci(A, T):\n"
                "    a_text = A.get('text')\n"
                "    t_text = T.get('text')\n"
                "    if not isinstance(a_text, str) or not isinstance(t_text, str):\n"
                "        return False\n"
                "    return a_text.strip().lower() == t_text.strip().lower()\n"
            )

        return path

    def test_runtime_monitor_supports_predicates_from_file_python_and_z3(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] | requiresCheck(A.text) | same_ci(A, T) |",
            ])
        )
        constraint_key = model.serialized_constraints[0]

        event_traces = [
            [
                {"concept:name": "A", "text": "CHK-42"},
                {"concept:name": "B", "text": "chk-42"},
            ],
            [
                {"concept:name": "A", "text": "CHK-99"},
                {"concept:name": "B", "text": "different"},
            ],
        ]

        predicate_file_path = self._create_predicate_file()
        try:
            python_results = MPDeclareRuntimeMonitor(
                model,
                consider_vacuity=False,
                backend="python",
                predicate_file_path=predicate_file_path,
            ).run(self._build_d4py_log_from_events(event_traces))

            z3_results = MPDeclareRuntimeMonitor(
                model,
                consider_vacuity=False,
                backend="z3",
                predicate_file_path=predicate_file_path,
            ).run(self._build_d4py_log_from_events(event_traces))

            self.assertEqual(
                python_results.get_event_states("case_0", 1),
                z3_results.get_event_states("case_0", 1),
            )
            self.assertEqual(
                python_results.get_event_states("case_1", 1),
                z3_results.get_event_states("case_1", 1),
            )

            self.assertEqual(
                python_results.get_event_states("case_0", 1)[constraint_key],
                TraceState.SATISFIED.value,
            )
            self.assertEqual(
                python_results.get_event_states("case_1", 1)[constraint_key],
                TraceState.VIOLATED.value,
            )
        finally:
            os.unlink(predicate_file_path)

    def test_analyzer_supports_predicates_from_file(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] | requiresCheck(A.text) | same_ci(A, T) |",
            ])
        )

        event_traces = [
            [
                {"concept:name": "A", "text": "CHK-1"},
                {"concept:name": "B", "text": "chk-1"},
            ],
            [
                {"concept:name": "A", "text": "CHK-2"},
                {"concept:name": "B", "text": "different"},
            ],
        ]

        predicate_file_path = self._create_predicate_file()
        try:
            event_log = self._build_d4py_log_from_events(event_traces)
            results = MPDeclareAnalyzer(
                event_log,
                model,
                consider_vacuity=False,
                predicate_file_path=predicate_file_path,
            ).run()

            state_df = results.get_metric("state")
            self.assertEqual(int(state_df.iloc[0, 0]), 1)
            self.assertEqual(int(state_df.iloc[1, 0]), 0)
        finally:
            os.unlink(predicate_file_path)

    def test_invalid_predicate_file_path_raises(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] | | |",
            ])
        )

        with self.assertRaises(RuntimeError):
            MPDeclareRuntimeMonitor(
                model,
                consider_vacuity=False,
                backend="python",
                predicate_file_path="/tmp/does_not_exist_predicates.py",
            )


if __name__ == "__main__":
    unittest.main()
