from __future__ import annotations

from typing import Any, Dict, List, Optional

import pandas as pd

from Declare4Py.Utils.Declare.Checkers import CheckerResult

ConflictExplanation = dict[str, Any]


class RuntimeMonitoringResultsBrowser:
    """Container for per-event runtime monitoring outcomes.

    Results layout:
    trace_id -> event_index -> list[CheckerResult]
    """

    def __init__(self,
                 timeline_results: Dict[str, List[List[CheckerResult]]],
                 serialized_constraints: List[str],
                 timeline_conflicts: Optional[Dict[str, List[List[bool]]]] = None,
                 timeline_conflict_explanations: Optional[Dict[str, List[List[Optional[ConflictExplanation]]]]] = None):
        self.timeline_results = timeline_results
        self.serialized_constraints = serialized_constraints
        self.timeline_conflicts = timeline_conflicts if timeline_conflicts is not None else {}
        self.timeline_conflict_explanations = (
            timeline_conflict_explanations if timeline_conflict_explanations is not None else {}
        )

    def get_trace_timeline(self, trace_id: str) -> List[List[CheckerResult]]:
        if trace_id not in self.timeline_results:
            raise RuntimeError(f"Trace {trace_id} is not present in monitoring results.")
        return self.timeline_results[trace_id]

    def get_event_states(self, trace_id: str, event_idx: int) -> Dict[str, str]:
        timeline = self._get_timeline_at_index(trace_id, event_idx)
        event_results = timeline[event_idx]
        return {
            self.serialized_constraints[idx]: event_results[idx].state.value
            for idx in range(len(event_results))
        }

    def get_event_conflicts(self, trace_id: str, event_idx: int) -> Dict[str, bool]:
        if trace_id not in self.timeline_conflicts:
            return {constraint: False for constraint in self.serialized_constraints}

        timeline = self._get_timeline_at_index(trace_id, event_idx, conflict=True)
        event_conflicts = timeline[event_idx]
        return {
            self.serialized_constraints[idx]: event_conflicts[idx]
            for idx in range(len(event_conflicts))
        }

    def get_event_conflict_explanations(
        self,
        trace_id: str,
        event_idx: int,
    ) -> Dict[str, Optional[ConflictExplanation]]:
        if trace_id not in self.timeline_conflict_explanations:
            return {constraint: None for constraint in self.serialized_constraints}

        timeline = self._get_timeline_at_index(trace_id, event_idx, conflict_details=True)
        event_conflict_details = timeline[event_idx]
        return {
            self.serialized_constraints[idx]: self._decorate_explanation(event_conflict_details[idx])
            for idx in range(len(event_conflict_details))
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
                    self.serialized_constraints[i]
                    for i in value
                    if isinstance(i, int) and 0 <= i < len(self.serialized_constraints)
                ]

        return decorated

    def _get_timeline_at_index(
        self,
        trace_id: str,
        event_idx: int,
        conflict: bool = False,
        conflict_details: bool = False,
    ) -> list:
        if conflict:
            timeline = self.timeline_conflicts[trace_id]
        elif conflict_details:
            timeline = self.timeline_conflict_explanations[trace_id]
        else:
            timeline = self.get_trace_timeline(trace_id)

        if event_idx < 0 or event_idx >= len(timeline):
            raise RuntimeError("Event index out of bounds for the selected trace.")
        return timeline

    def get_metric_frame(self, trace_id: str, metric: str) -> pd.DataFrame:
        if metric not in {"num_activations", "num_violations", "num_fulfillments", "num_pendings", "state"}:
            raise RuntimeError("Unsupported metric.")

        timeline = self.get_trace_timeline(trace_id)
        rows = []
        for event_results in timeline:
            row = []
            for result in event_results:
                val = getattr(result, metric)
                row.append(val.value if metric == "state" else val)
            rows.append(row)

        return pd.DataFrame(rows, columns=self.serialized_constraints)
