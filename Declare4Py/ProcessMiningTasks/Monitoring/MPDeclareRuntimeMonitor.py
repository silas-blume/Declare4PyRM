from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from Declare4Py.D4PyEventLog import D4PyEventLog
from Declare4Py.ProcessMiningTasks.AbstractMonitoring import AbstractMonitoring
from Declare4Py.ProcessMiningTasks.Monitoring.RUMPreprocessor import RUMModelPreprocessor
from Declare4Py.ProcessMiningTasks.Monitoring.RuntimeMonitoringResultsBrowser import RuntimeMonitoringResultsBrowser
from Declare4Py.ProcessMiningTasks.Monitoring.Z3RuntimeBackend import Z3RuntimeBackend
from Declare4Py.ProcessModels.DeclareModel import DeclareModel
from Declare4Py.Utils.Declare.Checkers import CheckerResult, ConstraintChecker
from Declare4Py.Utils.Declare.predicate_loader import DataPredicate, resolve_predicates

ConflictExplanation = dict[str, Any]


class MPDeclareRuntimeMonitor(AbstractMonitoring):
    """Runtime monitoring for MP-Declare models.

    Supports replay mode over full logs and streaming mode with event-by-event
    updates on case identifiers.
    """

    def __init__(self, declare_model: DeclareModel, consider_vacuity: bool = False,
                 backend: str = "python", rum_preprocessing: bool = False,
                 predicate_file_path: Optional[str] = None):
        super().__init__(None, declare_model)
        self.consider_vacuity = consider_vacuity
        self.backend = backend.lower().strip()
        self.rum_preprocessing = rum_preprocessing

        self._predicate_functions: Dict[str, DataPredicate] = resolve_predicates(
            predicate_file_path=predicate_file_path,
        )

        self._checker = ConstraintChecker(predicate_functions=self._predicate_functions)
        self._preprocessor = RUMModelPreprocessor()
        self._restore_map: Dict[str, str] = {}

        if self.rum_preprocessing:
            self.runtime_model, self._restore_map = self._preprocessor.preprocess_model(declare_model)
        else:
            self.runtime_model = declare_model

        self._z3_backend: Optional[Z3RuntimeBackend] = None
        if self.backend == "z3":
            self._z3_backend = Z3RuntimeBackend(
                consider_vacuity=consider_vacuity,
                predicate_functions=self._predicate_functions,
            )
        elif self.backend != "python":
            raise RuntimeError("Unsupported backend. Allowed values are 'python' and 'z3'.")

        self._display_constraints: List[str] = self._build_display_constraints(declare_model)

        self._concept_name: str = "concept:name"
        self._trace_events: Dict[str, List[dict]] = {}
        self._trace_completed: Dict[str, bool] = {}
        self._timeline_results: Dict[str, List[List[CheckerResult]]] = {}
        self._timeline_conflicts: Dict[str, List[List[bool]]] = {}
        self._timeline_conflict_explanations: Dict[str, List[List[Optional[ConflictExplanation]]]] = {}
        self._last_conflicts: Dict[str, Dict[str, bool]] = {}
        self._last_conflict_explanations: Dict[str, Dict[str, Optional[ConflictExplanation]]] = {}

    def reset(self) -> None:
        self._trace_events.clear()
        self._trace_completed.clear()
        self._timeline_results.clear()
        self._timeline_conflicts.clear()
        self._timeline_conflict_explanations.clear()
        self._last_conflicts.clear()
        self._last_conflict_explanations.clear()

    def run(self, event_log: Optional[D4PyEventLog] = None) -> RuntimeMonitoringResultsBrowser:
        if event_log is not None:
            self.event_log = event_log
        if self.event_log is None:
            raise RuntimeError("You must load the log before running runtime monitoring.")

        self.reset()
        self._concept_name = self.event_log.activity_key if self.event_log.activity_key is not None else "concept:name"

        for idx, trace in enumerate(self.event_log.get_log()):
            trace_id = self._extract_trace_id(trace.attributes, idx)
            self._initialize_trace_state(trace_id)

            for event_idx, event in enumerate(trace):
                self._trace_events[trace_id].append(dict(event))
                completed = event_idx == len(trace) - 1
                results, conflicts, conflict_explanations = self._evaluate_trace(trace_id, completed=completed)
                self._append_timeline_snapshot(trace_id, results, conflicts, conflict_explanations)

            if self._timeline_conflicts[trace_id] and self._timeline_conflict_explanations[trace_id]:
                self._set_last_trace_snapshot(
                    trace_id,
                    self._timeline_conflicts[trace_id][-1],
                    self._timeline_conflict_explanations[trace_id][-1],
                )

            self._trace_completed[trace_id] = True

        return self._build_results_browser()

    def process_event(self, trace_id: str, event: dict) -> Dict[str, CheckerResult]:
        self._ensure_trace_exists(trace_id)

        if self._trace_completed[trace_id]:
            raise RuntimeError("The selected trace has been finalized and cannot accept new events.")

        self._trace_events[trace_id].append(dict(event))
        results, conflicts, conflict_explanations = self._evaluate_trace(trace_id, completed=False)
        self._append_timeline_snapshot(trace_id, results, conflicts, conflict_explanations)
        self._set_last_trace_snapshot(trace_id, conflicts, conflict_explanations)
        return self._as_constraint_map(results)

    def finalize_trace(self, trace_id: str) -> Dict[str, CheckerResult]:
        if trace_id not in self._trace_events:
            raise RuntimeError("Cannot finalize an unknown trace id.")

        self._trace_completed[trace_id] = True
        results, conflicts, conflict_explanations = self._evaluate_trace(trace_id, completed=True)

        if self._timeline_results[trace_id]:
            self._timeline_results[trace_id][-1] = results
            self._timeline_conflicts[trace_id][-1] = conflicts
            self._timeline_conflict_explanations[trace_id][-1] = conflict_explanations
        else:
            self._timeline_results[trace_id].append(results)
            self._timeline_conflicts[trace_id].append(conflicts)
            self._timeline_conflict_explanations[trace_id].append(conflict_explanations)

        self._set_last_trace_snapshot(trace_id, conflicts, conflict_explanations)
        return self._as_constraint_map(results)

    def get_last_conflicts(self, trace_id: str) -> Dict[str, bool]:
        if trace_id not in self._last_conflicts:
            return {constraint: False for constraint in self._display_constraints}
        return self._last_conflicts[trace_id]

    def get_last_conflict_explanations(self, trace_id: str) -> Dict[str, Optional[ConflictExplanation]]:
        if trace_id not in self._last_conflict_explanations:
            return {constraint: None for constraint in self._display_constraints}
        return self._last_conflict_explanations[trace_id]

    def get_results_browser(self) -> RuntimeMonitoringResultsBrowser:
        return self._build_results_browser()

    def _evaluate_trace(
        self,
        trace_id: str,
        completed: bool,
    ) -> Tuple[List[CheckerResult], List[bool], List[Optional[ConflictExplanation]]]:
        trace_events = self._trace_events[trace_id]

        if self._z3_backend is not None:
            results = self._z3_backend.evaluate_trace(trace_events, self.runtime_model, self._concept_name, completed)
            conflicts, conflict_explanations = self._z3_backend.evaluate_conflicts_with_explanations(
                self.runtime_model,
                results,
            )
            return results, conflicts, conflict_explanations

        results = self._checker.check_trace_conformance(
            trace_events,
            self.runtime_model,
            consider_vacuity=self.consider_vacuity,
            concept_name=self._concept_name,
            completed=completed,
        )
        return results, [False for _ in results], [None for _ in results]

    def _as_constraint_map(self, results: List[CheckerResult]) -> Dict[str, CheckerResult]:
        return {
            self._display_constraints[idx]: results[idx]
            for idx in range(len(results))
        }

    def _as_conflict_map(self, conflicts: List[bool]) -> Dict[str, bool]:
        return {
            self._display_constraints[idx]: conflicts[idx]
            for idx in range(len(conflicts))
        }

    def _as_conflict_explanation_map(
        self,
        explanations: List[Optional[ConflictExplanation]],
    ) -> Dict[str, Optional[ConflictExplanation]]:
        return {
            self._display_constraints[idx]: self._decorate_explanation(explanations[idx])
            for idx in range(len(explanations))
        }

    def _decorate_explanation(self, explanation: Optional[ConflictExplanation]) -> Optional[ConflictExplanation]:
        if explanation is None:
            return None

        decorated = dict(explanation)

        for idx_field in [
            "unsat_core_constraint_indices",
            "core_constraint_indices",
            "contradicting_constraint_indices",
        ]:
            value = decorated.get(idx_field)
            if isinstance(value, list):
                decorated[idx_field.replace("_indices", "s")] = [
                    self._display_constraints[i]
                    for i in value
                    if isinstance(i, int) and 0 <= i < len(self._display_constraints)
                ]

        return decorated

    def _extract_trace_id(self, trace_attributes: dict, trace_idx: int) -> str:
        if self.event_log is not None and self.event_log.case_id_key in trace_attributes:
            return str(trace_attributes[self.event_log.case_id_key])
        if "concept:name" in trace_attributes:
            return str(trace_attributes["concept:name"])
        return f"trace_{trace_idx}"

    def _build_display_constraints(self, source_model: DeclareModel) -> List[str]:
        if self.rum_preprocessing and len(source_model.serialized_constraints) == len(self.runtime_model.serialized_constraints):
            # Preserve original user-facing constraint strings by index.
            return [str(constraint) for constraint in source_model.serialized_constraints]

        resolved_constraints: List[str] = []
        for serialized in self.runtime_model.serialized_constraints:
            restored = self._restore_map.get(serialized)
            resolved_constraints.append(str(restored if restored is not None else serialized))
        return resolved_constraints

    def _initialize_trace_state(self, trace_id: str) -> None:
        self._trace_events[trace_id] = []
        self._trace_completed[trace_id] = False
        self._timeline_results[trace_id] = []
        self._timeline_conflicts[trace_id] = []
        self._timeline_conflict_explanations[trace_id] = []

    def _ensure_trace_exists(self, trace_id: str) -> None:
        if trace_id not in self._trace_events:
            self._initialize_trace_state(trace_id)

    def _append_timeline_snapshot(
        self,
        trace_id: str,
        results: List[CheckerResult],
        conflicts: List[bool],
        conflict_explanations: List[Optional[ConflictExplanation]],
    ) -> None:
        self._timeline_results[trace_id].append(results)
        self._timeline_conflicts[trace_id].append(conflicts)
        self._timeline_conflict_explanations[trace_id].append(conflict_explanations)

    def _set_last_trace_snapshot(
        self,
        trace_id: str,
        conflicts: List[bool],
        conflict_explanations: List[Optional[ConflictExplanation]],
    ) -> None:
        self._last_conflicts[trace_id] = self._as_conflict_map(conflicts)
        self._last_conflict_explanations[trace_id] = self._as_conflict_explanation_map(conflict_explanations)

    def _build_results_browser(self) -> RuntimeMonitoringResultsBrowser:
        return RuntimeMonitoringResultsBrowser(
            self._timeline_results,
            self._display_constraints,
            self._timeline_conflicts,
            self._timeline_conflict_explanations,
        )
