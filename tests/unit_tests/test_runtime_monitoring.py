from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import tempfile
import unittest

from pm4py.objects.log.obj import Event, EventLog, Trace

from Declare4Py.D4PyEventLog import D4PyEventLog
from Declare4Py.ProcessMiningTasks.Monitoring.MPDeclareRuntimeMonitor import MPDeclareRuntimeMonitor
from Declare4Py.ProcessMiningTasks.Monitoring.RUMPreprocessor import RUMModelPreprocessor
from Declare4Py.ProcessModels.DeclareModel import DeclareModel, DeclareModelTemplate
from Declare4Py.Utils.Declare.Checkers import ConstraintChecker
from Declare4Py.Utils.Declare.TraceStates import TraceState


class RuntimeMonitoringTests(unittest.TestCase):

    @staticmethod
    def _build_model(model_text: str) -> DeclareModel:
        model = DeclareModel()
        model.parse_from_string(model_text)
        return model

    @staticmethod
    def _build_d4py_log(traces: list[list[str]]) -> D4PyEventLog:
        log = EventLog()
        log._properties["pm4py:param:timestamp_key"] = "time:timestamp"
        log._properties["pm4py:param:activity_key"] = "concept:name"

        start = datetime(2024, 1, 1, tzinfo=timezone.utc)
        for trace_idx, event_names in enumerate(traces):
            trace = Trace()
            trace.attributes["case:concept:name"] = f"case_{trace_idx}"
            trace.attributes["concept:name"] = f"case_{trace_idx}"

            for event_idx, event_name in enumerate(event_names):
                event = Event()
                event["concept:name"] = event_name
                event["time:timestamp"] = start + timedelta(seconds=event_idx)
                trace.append(event)

            log.append(trace)

        return D4PyEventLog(log=log)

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

    def test_replay_and_streaming_runtime_states(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] | | |",
            ])
        )

        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False)
        replay_results = monitor.run(self._build_d4py_log([["A", "B"]]))

        replay_event0 = replay_results.get_event_states("case_0", 0)
        replay_event1 = replay_results.get_event_states("case_0", 1)

        self.assertEqual(replay_event0["Response[A, B] | | |"], TraceState.POSSIBLY_VIOLATED.value)
        self.assertEqual(replay_event1["Response[A, B] | | |"], TraceState.SATISFIED.value)

        stream_monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False)
        first_event = {
            "concept:name": "A",
            "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc),
        }
        second_event = {
            "concept:name": "B",
            "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=1),
        }

        state_after_first = stream_monitor.process_event("case_0", first_event)
        state_after_second = stream_monitor.process_event("case_0", second_event)
        final_state = stream_monitor.finalize_trace("case_0")

        self.assertEqual(state_after_first["Response[A, B] | | |"].state, TraceState.POSSIBLY_VIOLATED)
        self.assertEqual(state_after_second["Response[A, B] | | |"].state, TraceState.POSSIBLY_SATISFIED)
        self.assertEqual(final_state["Response[A, B] | | |"].state, TraceState.SATISFIED)

    def test_checker_completed_flag_changes_prefix_state(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "Existence2[A] | |",
            ])
        )
        trace_prefix = [{"concept:name": "A", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc)}]

        checker = ConstraintChecker()
        prefix_result = checker.check_trace_conformance(
            trace_prefix,
            model,
            consider_vacuity=False,
            concept_name="concept:name",
            completed=False,
        )[0]
        completed_result = checker.check_trace_conformance(
            trace_prefix,
            model,
            consider_vacuity=False,
            concept_name="concept:name",
            completed=True,
        )[0]

        self.assertEqual(prefix_result.state, TraceState.POSSIBLY_VIOLATED)
        self.assertEqual(completed_result.state, TraceState.VIOLATED)

    def test_rum_preprocessor_normalizes_templates(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Not Succession[A, B] | | |",
                "Precedence[A, B] | | |",
            ])
        )

        processed_model, _ = RUMModelPreprocessor().preprocess_model(model)

        self.assertEqual(processed_model.constraints[0]["template"], DeclareModelTemplate.NOT_RESPONSE)
        self.assertEqual(processed_model.constraints[1]["template"], DeclareModelTemplate.PRECEDENCE)
        self.assertEqual(processed_model.constraints[1]["activities"], ["B", "A"])

    def test_rum_preprocessor_keeps_untranslated_templates(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] | | |",
            ])
        )

        processed_model, _ = RUMModelPreprocessor().preprocess_model(model)
        self.assertEqual(processed_model.constraints[0]["template"], DeclareModelTemplate.RESPONSE)
        self.assertEqual(processed_model.constraints[0]["activities"], ["A", "B"])

    def test_z3_backend_matches_python_backend_replay(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "activity C",
                "Response[A, B] | | |",
                "Precedence[A, B] | | |",
                "Chain Response[B, C] | | |",
                "Not Response[C, A] | | |",
                "Existence2[A] | |",
                "Absence2[C] | |",
            ])
        )

        event_log = self._build_d4py_log([
            ["A", "B", "C"],
            ["A", "C"],
        ])

        python_monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="python")
        z3_monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        python_results = python_monitor.run(event_log)
        z3_results = z3_monitor.run(event_log)

        for trace_id in ["case_0", "case_1"]:
            py_timeline = python_results.get_trace_timeline(trace_id)
            z3_timeline = z3_results.get_trace_timeline(trace_id)
            self.assertEqual(len(py_timeline), len(z3_timeline))

            for event_idx in range(len(py_timeline)):
                self.assertEqual(
                    python_results.get_event_states(trace_id, event_idx),
                    z3_results.get_event_states(trace_id, event_idx),
                )

    def test_conflict_detection_flags(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] | | |",
                "Not Response[A, B] | | |",
            ])
        )

        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        events = [
            {"concept:name": "A", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc)},
            {"concept:name": "B", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=1)},
            {"concept:name": "A", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=2)},
        ]

        for event in events:
            monitor.process_event("case_conflict", event)
        monitor.finalize_trace("case_conflict")

        conflicts = monitor.get_last_conflicts("case_conflict")
        self.assertTrue(conflicts["Response[A, B] | | |"])
        self.assertTrue(conflicts["Not Response[A, B] | | |"])

    def test_conflict_explanations_have_unsat_core_payload(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] | | |",
                "Not Response[A, B] | | |",
            ])
        )

        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event(
            "case_payload",
            {"concept:name": "A", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc)},
        )

        explanation_map = monitor.get_last_conflict_explanations("case_payload")
        pos_expl = explanation_map["Response[A, B] | | |"]
        neg_expl = explanation_map["Not Response[A, B] | | |"]

        self.assertIsNotNone(pos_expl)
        self.assertIsNotNone(neg_expl)
        assert pos_expl is not None
        assert neg_expl is not None

        self.assertEqual(pos_expl["obligation_family"], "response")
        self.assertEqual(neg_expl["obligation_family"], "response")
        self.assertEqual(pos_expl["polarity"], "positive")
        self.assertEqual(neg_expl["polarity"], "negative")

        self.assertIn("Not Response[A, B] | | |", pos_expl["contradicting_constraints"])
        self.assertIn("Response[A, B] | | |", neg_expl["contradicting_constraints"])
        self.assertIn("Response[A, B] | | |", pos_expl["unsat_core_constraints"])
        self.assertIn("Not Response[A, B] | | |", pos_expl["unsat_core_constraints"])

    def test_results_browser_exposes_conflict_explanations(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Chain Response[A, B] | | |",
                "Not Chain Response[A, B] | | |",
            ])
        )

        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event(
            "case_browser",
            {"concept:name": "A", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc)},
        )
        browser = monitor.get_results_browser()
        explanations = browser.get_event_conflict_explanations("case_browser", 0)

        chain_expl = explanations["Chain Response[A, B] | | |"]
        not_chain_expl = explanations["Not Chain Response[A, B] | | |"]
        self.assertIsNotNone(chain_expl)
        self.assertIsNotNone(not_chain_expl)
        assert chain_expl is not None
        assert not_chain_expl is not None

        self.assertEqual(chain_expl["obligation_family"], "chain_response")
        self.assertEqual(chain_expl["polarity"], "positive")
        self.assertEqual(not_chain_expl["polarity"], "negative")
        self.assertIn("Not Chain Response[A, B] | | |", chain_expl["contradicting_constraints"])

    def test_python_backend_returns_empty_conflict_explanations(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] | | |",
            ])
        )

        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="python")
        monitor.process_event(
            "case_python",
            {"concept:name": "A", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc)},
        )

        explanation_map = monitor.get_last_conflict_explanations("case_python")
        self.assertIsNone(explanation_map["Response[A, B] | | |"])

    def test_end_to_end_decl_file_runtime_monitoring_with_early_conflicts(self):
        decl_content = "\n".join([
            "activity A",
            "activity B",
            "Response[A, B] | | |",
            "Not Response[A, B] | | |",
        ])

        tmp_path = ""
        with tempfile.NamedTemporaryFile("w", suffix=".decl", delete=False) as fh:
            fh.write(decl_content)
            tmp_path = fh.name

        try:
            parsed_model = DeclareModel().parse_from_file(tmp_path)

            # Streaming: early conflict already detectable after first activation.
            stream_monitor = MPDeclareRuntimeMonitor(parsed_model, consider_vacuity=False, backend="z3")
            stream_monitor.process_event(
                "case_e2e",
                {"concept:name": "A", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc)},
            )
            early_conflicts = stream_monitor.get_last_conflicts("case_e2e")
            self.assertTrue(early_conflicts["Response[A, B] | | |"])
            self.assertTrue(early_conflicts["Not Response[A, B] | | |"])

            early_explanations = stream_monitor.get_last_conflict_explanations("case_e2e")
            self.assertIsNotNone(early_explanations["Response[A, B] | | |"])

            # Replay: full Declare4Py path from D4PyEventLog to results browser explanations.
            replay_monitor = MPDeclareRuntimeMonitor(parsed_model, consider_vacuity=False, backend="z3")
            replay_log = self._build_d4py_log([["A", "B"], ["A"]])
            browser = replay_monitor.run(replay_log)

            event0_conflicts = browser.get_event_conflicts("case_0", 0)
            self.assertTrue(event0_conflicts["Response[A, B] | | |"])
            self.assertTrue(event0_conflicts["Not Response[A, B] | | |"])

            event0_explanations = browser.get_event_conflict_explanations("case_0", 0)
            self.assertIsNotNone(event0_explanations["Response[A, B] | | |"])
            self.assertIsNotNone(event0_explanations["Not Response[A, B] | | |"])

        finally:
            if tmp_path and Path(tmp_path).exists():
                os.remove(tmp_path)

    def test_no_activation_no_conflicts_and_no_explanations(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] | | |",
                "Not Response[A, B] | | |",
            ])
        )

        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event(
            "case_no_activation",
            {"concept:name": "B", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc)},
        )

        conflicts = monitor.get_last_conflicts("case_no_activation")
        explanations = monitor.get_last_conflict_explanations("case_no_activation")
        self.assertFalse(conflicts["Response[A, B] | | |"])
        self.assertFalse(conflicts["Not Response[A, B] | | |"])
        self.assertIsNone(explanations["Response[A, B] | | |"])
        self.assertIsNone(explanations["Not Response[A, B] | | |"])

    def test_data_conditions_gate_conflict_activation(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] |A.segment is premium | |",
                "Not Response[A, B] |A.segment is premium | |",
            ])
        )

        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")

        # Non-matching data condition: no activation, so no contradiction.
        monitor.process_event(
            "case_data_cond",
            {
                "concept:name": "A",
                "segment": "basic",
                "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc),
            },
        )
        initial_conflicts = monitor.get_last_conflicts("case_data_cond")
        initial_explanations = monitor.get_last_conflict_explanations("case_data_cond")
        self.assertFalse(initial_conflicts["Response[A, B] |A.segment is premium | |"])
        self.assertFalse(initial_conflicts["Not Response[A, B] |A.segment is premium | |"])
        self.assertIsNone(initial_explanations["Response[A, B] |A.segment is premium | |"])

        # Matching data condition: both opposite obligations become active and conflict.
        monitor.process_event(
            "case_data_cond",
            {
                "concept:name": "A",
                "segment": "premium",
                "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=1),
            },
        )
        conflicts = monitor.get_last_conflicts("case_data_cond")
        explanations = monitor.get_last_conflict_explanations("case_data_cond")
        self.assertTrue(conflicts["Response[A, B] |A.segment is premium | |"])
        self.assertTrue(conflicts["Not Response[A, B] |A.segment is premium | |"])

        response_expl = explanations["Response[A, B] |A.segment is premium | |"]
        self.assertIsNotNone(response_expl)
        assert response_expl is not None
        self.assertEqual(response_expl["obligation_family"], "response")
        self.assertIn(
            "Not Response[A, B] |A.segment is premium | |",
            response_expl["contradicting_constraints"],
        )

    def test_data_conditions_correlation_affects_runtime_states(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] |A.segment is premium |T.segment is premium |",
            ])
        )

        event_traces = [
            [
                {"concept:name": "A", "segment": "premium"},
                {"concept:name": "B", "segment": "premium"},
            ],
            [
                {"concept:name": "A", "segment": "premium"},
                {"concept:name": "B", "segment": "basic"},
            ],
            [
                {"concept:name": "A", "segment": "basic"},
                {"concept:name": "B", "segment": "premium"},
            ],
        ]

        python_monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="python")
        python_results = python_monitor.run(self._build_d4py_log_from_events(event_traces))

        z3_monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        z3_results = z3_monitor.run(self._build_d4py_log_from_events(event_traces))

        for trace_id in ["case_0", "case_1", "case_2"]:
            self.assertEqual(
                python_results.get_event_states(trace_id, 1),
                z3_results.get_event_states(trace_id, 1),
            )

        self.assertEqual(
            python_results.get_event_states("case_0", 1)["Response[A, B] |A.segment is premium |T.segment is premium |"],
            TraceState.SATISFIED.value,
        )
        self.assertEqual(
            python_results.get_event_states("case_1", 1)["Response[A, B] |A.segment is premium |T.segment is premium |"],
            TraceState.VIOLATED.value,
        )
        self.assertEqual(
            python_results.get_event_states("case_2", 1)["Response[A, B] |A.segment is premium |T.segment is premium |"],
            TraceState.VIOLATED.value,
        )

    def test_multiple_conflict_families_detected_with_explanations(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] | | |",
                "Not Response[A, B] | | |",
                "Precedence[A, B] | | |",
                "Not Precedence[A, B] | | |",
            ])
        )

        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        # First A activates Response/Not Response obligations.
        monitor.process_event(
            "case_multi",
            {"concept:name": "A", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc)},
        )
        # Then B activates Precedence/Not Precedence obligations too.
        monitor.process_event(
            "case_multi",
            {"concept:name": "B", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=1)},
        )

        conflicts = monitor.get_last_conflicts("case_multi")
        explanations = monitor.get_last_conflict_explanations("case_multi")

        self.assertTrue(conflicts["Response[A, B] | | |"])
        self.assertTrue(conflicts["Not Response[A, B] | | |"])

        response_expl = explanations["Response[A, B] | | |"]
        self.assertIsNotNone(response_expl)
        assert response_expl is not None
        self.assertEqual(response_expl["obligation_family"], "response")

        # Unsat cores are subset-minimal: additional contradictory families may or may not
        # be included in the core once one contradiction already proves unsat.
        precedence_expl = explanations["Precedence[A, B] | | |"]
        if precedence_expl is not None:
            self.assertEqual(precedence_expl["obligation_family"], "precedence")

    def test_precedence_family_conflict_detected_when_isolated(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Precedence[A, B] | | |",
                "Not Precedence[A, B] | | |",
            ])
        )

        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event(
            "case_prec",
            {"concept:name": "A", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc)},
        )
        monitor.process_event(
            "case_prec",
            {"concept:name": "B", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=1)},
        )

        conflicts = monitor.get_last_conflicts("case_prec")
        explanations = monitor.get_last_conflict_explanations("case_prec")
        self.assertTrue(conflicts["Precedence[A, B] | | |"])
        self.assertTrue(conflicts["Not Precedence[A, B] | | |"])

        prec_expl = explanations["Precedence[A, B] | | |"]
        not_prec_expl = explanations["Not Precedence[A, B] | | |"]
        self.assertIsNotNone(prec_expl)
        self.assertIsNotNone(not_prec_expl)
        assert prec_expl is not None
        assert not_prec_expl is not None
        self.assertEqual(prec_expl["obligation_family"], "precedence")
        self.assertEqual(not_prec_expl["obligation_family"], "precedence")

    def test_conflict_explanation_payload_has_stable_schema(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] | | |",
                "Not Response[A, B] | | |",
            ])
        )

        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event(
            "case_schema",
            {"concept:name": "A", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc)},
        )

        explanation = monitor.get_last_conflict_explanations("case_schema")["Response[A, B] | | |"]
        self.assertIsNotNone(explanation)
        assert explanation is not None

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
        self.assertTrue(expected_keys.issubset(set(explanation.keys())))

    def test_results_browser_out_of_bounds_for_conflict_explanations(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] | | |",
            ])
        )

        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event(
            "case_bounds",
            {"concept:name": "A", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc)},
        )
        browser = monitor.get_results_browser()

        with self.assertRaises(RuntimeError):
            browser.get_event_conflict_explanations("case_bounds", 2)

    def test_finalize_unknown_trace_raises(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "Existence[A] | |",
            ])
        )
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        with self.assertRaises(RuntimeError):
            monitor.finalize_trace("unknown")

    def test_process_event_after_finalize_raises(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "Existence[A] | |",
            ])
        )
        monitor = MPDeclareRuntimeMonitor(model, consider_vacuity=False, backend="z3")
        monitor.process_event(
            "case_done",
            {"concept:name": "A", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc)},
        )
        monitor.finalize_trace("case_done")
        with self.assertRaises(RuntimeError):
            monitor.process_event(
                "case_done",
                {"concept:name": "A", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=1)},
            )

    def test_rum_preprocessing_conflict_explanations_use_original_constraint_strings(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Response[A, B] | | |",
                "Not Succession[A, B] | | |",
            ])
        )

        # With preprocessing, Not Succession is normalized internally to Not Response,
        # but API-level conflict explanations should still use the original string.
        monitor = MPDeclareRuntimeMonitor(
            model,
            consider_vacuity=False,
            backend="z3",
            rum_preprocessing=True,
        )
        monitor.process_event(
            "case_rum",
            {"concept:name": "A", "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc)},
        )
        explanations = monitor.get_last_conflict_explanations("case_rum")

        self.assertIn("Not Succession[A, B] | | |", explanations)
        response_expl = explanations["Response[A, B] | | |"]
        self.assertIsNotNone(response_expl)
        assert response_expl is not None
        self.assertIn("Not Succession[A, B] | | |", response_expl["contradicting_constraints"])


class RuntimeMonitoringExamplesTests(unittest.TestCase):
    """Example-style tests that double as executable documentation."""

    @staticmethod
    def _build_model(model_text: str) -> DeclareModel:
        model = DeclareModel()
        model.parse_from_string(model_text)
        return model

    def test_example_streaming_conflict_diagnostics(self):
        model = self._build_model(
            "\n".join([
                "activity Pay",
                "activity Archive",
                "Response[Pay, Archive] | | |",
                "Not Response[Pay, Archive] | | |",
            ])
        )
        monitor = MPDeclareRuntimeMonitor(model, backend="z3")
        monitor.process_event(
            "order_1",
            {
                "concept:name": "Pay",
                "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc),
            },
        )

        # This demonstrates the intended API for diagnostics consumers.
        conflict_flags = monitor.get_last_conflicts("order_1")
        conflict_details = monitor.get_last_conflict_explanations("order_1")

        self.assertIsNotNone(conflict_details["Response[Pay, Archive] | | |"])
        assert conflict_details["Response[Pay, Archive] | | |"] is not None

        self.assertTrue(conflict_flags["Response[Pay, Archive] | | |"])
        self.assertTrue(conflict_flags["Not Response[Pay, Archive] | | |"])
        self.assertEqual(
            conflict_details["Response[Pay, Archive] | | |"]["contradicting_constraints"],
            ["Not Response[Pay, Archive] | | |"],
        )

    def test_example_replay_results_browser_diagnostics(self):
        model = self._build_model(
            "\n".join([
                "activity A",
                "activity B",
                "Precedence[A, B] | | |",
                "Not Precedence[A, B] | | |",
            ])
        )

        log = EventLog()
        log._properties["pm4py:param:timestamp_key"] = "time:timestamp"
        log._properties["pm4py:param:activity_key"] = "concept:name"
        trace = Trace()
        trace.attributes["case:concept:name"] = "case_example"
        trace.attributes["concept:name"] = "case_example"

        ev_a = Event()
        ev_a["concept:name"] = "A"
        ev_a["time:timestamp"] = datetime(2024, 1, 1, tzinfo=timezone.utc)
        ev_b = Event()
        ev_b["concept:name"] = "B"
        ev_b["time:timestamp"] = datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=1)
        trace.append(ev_a)
        trace.append(ev_b)
        log.append(trace)

        monitor = MPDeclareRuntimeMonitor(model, backend="z3")
        browser = monitor.run(D4PyEventLog(log=log))
        diagnostics = browser.get_event_conflict_explanations("case_example", 1)

        self.assertIsNotNone(diagnostics["Precedence[A, B] | | |"])
        self.assertIsNotNone(diagnostics["Not Precedence[A, B] | | |"])


if __name__ == "__main__":
    unittest.main()
