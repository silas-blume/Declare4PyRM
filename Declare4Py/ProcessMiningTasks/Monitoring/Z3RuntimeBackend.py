from __future__ import annotations

from datetime import timedelta
from typing import Any, Dict, List, Optional

from Declare4Py.ProcessModels.DeclareModel import (
    DeclareModel,
    DeclareModelConditionParserUtility,
    DeclareModelTemplate,
)
from Declare4Py.Utils.Declare.TraceStates import TraceState
from Declare4Py.Utils.Declare.Checkers import CheckerResult, ConstraintChecker
from Declare4Py.Utils.Declare.predicate_loader import DataPredicate

_SAFE_GLOBALS = {"__builtins__": None}


class Z3RuntimeBackend:
    """SMT-backed runtime backend for MP-Declare monitoring.

    Constraint semantics are encoded at template-level as event-indexed Boolean
    formulas and aggregated through SMT arithmetic.
    """

    def __init__(
        self,
        consider_vacuity: bool = False,
        predicate_functions: Optional[Dict[str, DataPredicate]] = None,
    ):
        try:
            import z3  # type: ignore
        except ImportError as exc:
            raise RuntimeError("z3-solver is required for the z3 monitoring backend.") from exc

        self.z3 = z3
        self.consider_vacuity = consider_vacuity
        self._predicate_functions: Dict[str, DataPredicate] = dict(predicate_functions or {})
        self._safe_globals: Dict[str, object] = dict(_SAFE_GLOBALS)
        if self._predicate_functions:
            self._safe_globals.update(self._predicate_functions)

        self._fallback_checker = ConstraintChecker(predicate_functions=self._predicate_functions)
        self._cond_parser = DeclareModelConditionParserUtility()

        self._dispatch = {
            DeclareModelTemplate.CHOICE.templ_str: self._check_choice,
            DeclareModelTemplate.EXCLUSIVE_CHOICE.templ_str: self._check_exclusive_choice,
            DeclareModelTemplate.EXISTENCE.templ_str: self._check_existence,
            DeclareModelTemplate.ABSENCE.templ_str: self._check_absence,
            DeclareModelTemplate.EXACTLY.templ_str: self._check_exactly,
            DeclareModelTemplate.INIT.templ_str: self._check_init,
            DeclareModelTemplate.END.templ_str: self._check_end,
            DeclareModelTemplate.RESPONDED_EXISTENCE.templ_str: self._check_responded_existence,
            DeclareModelTemplate.RESPONSE.templ_str: self._check_response,
            DeclareModelTemplate.ALTERNATE_RESPONSE.templ_str: self._check_alternate_response,
            DeclareModelTemplate.CHAIN_RESPONSE.templ_str: self._check_chain_response,
            DeclareModelTemplate.PRECEDENCE.templ_str: self._check_precedence,
            DeclareModelTemplate.ALTERNATE_PRECEDENCE.templ_str: self._check_alternate_precedence,
            DeclareModelTemplate.CHAIN_PRECEDENCE.templ_str: self._check_chain_precedence,
            DeclareModelTemplate.NOT_RESPONDED_EXISTENCE.templ_str: self._check_not_responded_existence,
            DeclareModelTemplate.NOT_RESPONSE.templ_str: self._check_not_response,
            DeclareModelTemplate.NOT_PRECEDENCE.templ_str: self._check_not_precedence,
            DeclareModelTemplate.NOT_CHAIN_PRECEDENCE.templ_str: self._check_not_chain_precedence,
            DeclareModelTemplate.NOT_CHAIN_RESPONSE.templ_str: self._check_not_chain_response,
            DeclareModelTemplate.SUCCESSION.templ_str: self._check_succession,
            DeclareModelTemplate.CO_EXISTENCE.templ_str: self._check_co_existence,
            DeclareModelTemplate.ALTERNATE_SUCCESSION.templ_str: self._check_alternate_succession,
            DeclareModelTemplate.CHAIN_SUCCESSION.templ_str: self._check_chain_succession,
            DeclareModelTemplate.NOT_SUCCESSION.templ_str: self._check_not_succession,
            DeclareModelTemplate.NOT_CO_EXISTENCE.templ_str: self._check_not_co_existence,
            DeclareModelTemplate.NOT_CHAIN_SUCCESSION.templ_str: self._check_not_chain_succession,
        }

    def evaluate_trace(self, trace: list, model: DeclareModel, concept_name: str,
                       completed: bool) -> List[CheckerResult]:
        results: List[CheckerResult] = []
        for idx, constraint in enumerate(model.constraints):
            evaluator = self._dispatch.get(self._template_dispatch_key(constraint.get("template")))
            if evaluator is None:
                results.append(self._fallback_single_constraint(trace, model, idx, concept_name, completed))
                continue

            rules = self._build_rules(constraint)
            result = evaluator(trace, constraint, rules, concept_name, completed)
            results.append(result)
        return results

    def evaluate_conflicts(self, model: DeclareModel, results: List[CheckerResult]) -> List[bool]:
        conflicts, _ = self.evaluate_conflicts_with_explanations(model, results)
        return conflicts

    def evaluate_conflicts_with_explanations(
        self,
        model: DeclareModel,
        results: List[CheckerResult],
    ) -> tuple[List[bool], List[dict[str, Any] | None]]:
        """Compute semantic conflicts with unsat cores over obligation clauses.

        We model positive and negative obligations as tracked assertions over the
        same obligation atoms. If obligations are contradictory, the unsat core
        identifies the contributing constraints.
        """
        conflicts = [False for _ in results]
        explanations: List[dict[str, Any] | None] = [None for _ in results]
        obligation_entries = self._build_obligations(model, results)

        if not any(entry is not None for entry in obligation_entries):
            return conflicts, explanations

        solver = self.z3.Solver()
        solver.set(unsat_core=True)

        obligation_atoms = {}
        tracked_idx_by_label: dict[str, int] = {}
        tracked_payload_by_label: dict[str, dict[str, Any]] = {}

        for idx, entry in enumerate(obligation_entries):
            if entry is None:
                continue

            family, activities, must_hold = entry
            atom_key = (family, tuple(activities))
            if atom_key not in obligation_atoms:
                atom_name = f"obl_{family}_{len(obligation_atoms)}"
                obligation_atoms[atom_key] = self.z3.Bool(atom_name)

            atom = obligation_atoms[atom_key]
            requirement = atom if must_hold else self.z3.Not(atom)

            label_name = f"conf_{idx}"
            label = self.z3.Bool(label_name)
            solver.assert_and_track(requirement, label)
            tracked_idx_by_label[label_name] = idx
            tracked_payload_by_label[label_name] = {
                "constraint_index": idx,
                "obligation_family": family,
                "activities": list(activities),
                "polarity": "positive" if must_hold else "negative",
                "atom_key": atom_key,
            }

        if solver.check() != self.z3.unsat:
            return conflicts, explanations

        core_labels = [str(label) for label in solver.unsat_core()]
        core_indices = sorted({tracked_idx_by_label[label] for label in core_labels if label in tracked_idx_by_label})

        by_atom: dict[tuple[str, tuple[str, ...]], dict[str, list[int]]] = {}
        payload_by_idx: dict[int, dict[str, Any]] = {}
        for label_name in core_labels:
            payload = tracked_payload_by_label.get(label_name)
            if payload is None:
                continue

            idx = int(payload["constraint_index"])
            payload_by_idx[idx] = payload
            atom_key = payload["atom_key"]
            if atom_key not in by_atom:
                by_atom[atom_key] = {"positive": [], "negative": []}

            polarity = payload["polarity"]
            by_atom[atom_key][polarity].append(idx)

        for atom_key, polarity_map in by_atom.items():
            positives = sorted(set(polarity_map["positive"]))
            negatives = sorted(set(polarity_map["negative"]))
            if not positives or not negatives:
                continue

            family, activities = atom_key
            atom_core = sorted(set(positives + negatives))

            for idx in atom_core:
                is_positive = idx in positives
                contradicting_indices = negatives if is_positive else positives
                conflicts[idx] = True
                explanations[idx] = {
                    "constraint_index": idx,
                    "obligation_family": family,
                    "activities": list(activities),
                    "polarity": "positive" if is_positive else "negative",
                    "unsat_core_labels": core_labels,
                    "unsat_core_constraint_indices": core_indices,
                    "core_constraint_indices": atom_core,
                    "contradicting_constraint_indices": contradicting_indices,
                }

        # Defensive fallback: if Z3 gives a core label we could not map to an atom pair,
        # still report it as a conflict contributor in a generic payload.
        for idx in core_indices:
            if explanations[idx] is None:
                conflicts[idx] = True
                payload = payload_by_idx.get(idx)
                explanations[idx] = {
                    "constraint_index": idx,
                    "obligation_family": payload.get("obligation_family") if payload else "unknown",
                    "activities": payload.get("activities") if payload else [],
                    "polarity": payload.get("polarity") if payload else "unknown",
                    "unsat_core_labels": core_labels,
                    "unsat_core_constraint_indices": core_indices,
                    "core_constraint_indices": [idx],
                    "contradicting_constraint_indices": [],
                }

        return conflicts, explanations

    def _fallback_single_constraint(self, trace: list, model: DeclareModel, idx: int,
                                    concept_name: str, completed: bool) -> CheckerResult:
        tmp_model = DeclareModel()
        tmp_model.constraints = [model.constraints[idx]]
        tmp_model.serialized_constraints = [model.serialized_constraints[idx]]
        fallback = self._fallback_checker.check_trace_conformance(
            trace,
            tmp_model,
            consider_vacuity=self.consider_vacuity,
            concept_name=concept_name,
            completed=completed,
        )
        return fallback[0]

    @staticmethod
    def _template_dispatch_key(template: object) -> str:
        if isinstance(template, DeclareModelTemplate):
            return template.templ_str

        templ_str = getattr(template, "templ_str", None)
        if isinstance(templ_str, str):
            return templ_str

        text = str(template).strip().strip('"')
        if text.startswith("<Template.") and ":" in text:
            return text[len("<Template."):text.index(":")].strip()
        return text

    def _build_rules(self, constraint: dict) -> dict:
        template: DeclareModelTemplate = constraint["template"]
        conditions = constraint.get("condition", [])

        activation = conditions[0] if conditions else ""
        correlation = conditions[1] if template.is_binary and len(conditions) > 1 else ""
        time_cond = conditions[-1] if conditions else ""

        rules = {
            "vacuous_satisfaction": self.consider_vacuity,
            "activation": self._cond_parser.parse_data_cond(activation),
            "time": self._cond_parser.parse_time_cond(time_cond),
        }

        if template.is_binary:
            rules["correlation"] = self._cond_parser.parse_data_cond(correlation)
        if template.supports_cardinality:
            rules["n"] = int(constraint.get("n", 1))
        return rules

    def _count_true(self, values: List[bool]) -> int:
        if not values:
            return 0
        count_expr = self.z3.Sum([self.z3.If(self.z3.BoolVal(v), 1, 0) for v in values])
        simplified = self.z3.simplify(count_expr)
        return int(str(simplified))

    def _activation_holds(self, event: dict, activation_rule: str) -> bool:
        locl = {"A": event}
        return bool(eval(activation_rule, self._safe_globals, locl))

    def _activation_holds_with_time(self, event: dict, activation_rule: str, time_rule: str,
                                    ref_event: dict | None) -> bool:
        if not self._activation_holds(event, activation_rule):
            return False
        if ref_event is None:
            return False
        locl = {"A": event, "T": ref_event, "timedelta": timedelta, "abs": abs, "float": float}
        return bool(eval(time_rule, self._safe_globals, locl))

    def _pair_holds(self, activation_event: dict, target_event: dict,
                    correlation_rule: str, time_rule: str) -> bool:
        locl = {
            "A": activation_event,
            "T": target_event,
            "timedelta": timedelta,
            "abs": abs,
            "float": float,
        }
        return bool(eval(correlation_rule, self._safe_globals, locl) and eval(time_rule, self._safe_globals, locl))

    @staticmethod
    def _as_result(num_fulfillments: int | None, num_violations: int | None,
                   num_pendings: int | None, num_activations: int | None,
                   state: TraceState) -> CheckerResult:
        return CheckerResult(
            num_fulfillments=num_fulfillments,
            num_violations=num_violations,
            num_pendings=num_pendings,
            num_activations=num_activations,
            state=state,
        )

    @staticmethod
    def _state_vacuity_zero(completed: bool) -> TraceState:
        return TraceState.VIOLATED if completed else TraceState.POSSIBLY_VIOLATED

    def _check_choice(self, trace: list, constraint: dict, rules: dict,
                      concept_name: str, completed: bool) -> CheckerResult:
        act_a, act_b = constraint["activities"]
        ref_event = trace[0] if trace else None
        matched = False
        for event in trace:
            if event.get(concept_name) == act_a or event.get(concept_name) == act_b:
                if self._activation_holds_with_time(event, rules["activation"], rules["time"], ref_event):
                    matched = True
                    break

        if not completed and not matched:
            state = TraceState.POSSIBLY_VIOLATED
        elif completed and not matched:
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED
        return self._as_result(None, None, None, None, state)

    def _check_exclusive_choice(self, trace: list, constraint: dict, rules: dict,
                                concept_name: str, completed: bool) -> CheckerResult:
        act_a, act_b = constraint["activities"]
        ref_event = trace[0] if trace else None
        a_occurs = False
        b_occurs = False

        for event in trace:
            if not a_occurs and event.get(concept_name) == act_a:
                a_occurs = self._activation_holds_with_time(event, rules["activation"], rules["time"], ref_event)
            if not b_occurs and event.get(concept_name) == act_b:
                b_occurs = self._activation_holds_with_time(event, rules["activation"], rules["time"], ref_event)
            if a_occurs and b_occurs:
                break

        if not completed and (not a_occurs and not b_occurs):
            state = TraceState.POSSIBLY_VIOLATED
        elif not completed and (a_occurs ^ b_occurs):
            state = TraceState.POSSIBLY_SATISFIED
        elif (a_occurs and b_occurs) or (completed and (not a_occurs and not b_occurs)):
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED
        return self._as_result(None, None, None, None, state)

    def _unary_activation_count(self, trace: list, activity: str, activation_rule: str,
                                time_rule: str, concept_name: str) -> int:
        ref_event = trace[0] if trace else None
        flags = [
            event.get(concept_name) == activity
            and self._activation_holds_with_time(event, activation_rule, time_rule, ref_event)
            for event in trace
        ]
        return self._count_true(flags)

    def _check_existence(self, trace: list, constraint: dict, rules: dict,
                         concept_name: str, completed: bool) -> CheckerResult:
        count = self._unary_activation_count(trace, constraint["activities"][0], rules["activation"],
                                             rules["time"], concept_name)
        n = rules["n"]
        if not completed and count < n:
            state = TraceState.POSSIBLY_VIOLATED
        elif completed and count < n:
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED
        return self._as_result(None, None, None, None, state)

    def _check_absence(self, trace: list, constraint: dict, rules: dict,
                       concept_name: str, completed: bool) -> CheckerResult:
        count = self._unary_activation_count(trace, constraint["activities"][0], rules["activation"],
                                             rules["time"], concept_name)
        n = rules["n"]
        if not completed and count < n:
            state = TraceState.POSSIBLY_SATISFIED
        elif count >= n:
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED
        return self._as_result(None, None, None, None, state)

    def _check_exactly(self, trace: list, constraint: dict, rules: dict,
                       concept_name: str, completed: bool) -> CheckerResult:
        count = self._unary_activation_count(trace, constraint["activities"][0], rules["activation"],
                                             rules["time"], concept_name)
        n = rules["n"]
        if not completed and count < n:
            state = TraceState.POSSIBLY_VIOLATED
        elif not completed and count == n:
            state = TraceState.POSSIBLY_SATISFIED
        elif count > n or (completed and count < n):
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED
        return self._as_result(None, None, None, None, state)

    def _check_init(self, trace: list, constraint: dict, rules: dict,
                    concept_name: str, completed: bool) -> CheckerResult:
        if not trace:
            state = TraceState.VIOLATED if completed else TraceState.POSSIBLY_VIOLATED
            return self._as_result(None, None, None, None, state)

        state = TraceState.VIOLATED
        first = trace[0]
        if first.get(concept_name) == constraint["activities"][0] and self._activation_holds(first, rules["activation"]):
            state = TraceState.SATISFIED
        return self._as_result(None, None, None, None, state)

    def _check_end(self, trace: list, constraint: dict, rules: dict,
                   concept_name: str, completed: bool) -> CheckerResult:
        if not trace:
            state = TraceState.VIOLATED if completed else TraceState.POSSIBLY_VIOLATED
            return self._as_result(None, None, None, None, state)

        state = TraceState.VIOLATED
        last = trace[-1]
        if last.get(concept_name) == constraint["activities"][0] and self._activation_holds(last, rules["activation"]):
            state = TraceState.SATISFIED
        return self._as_result(None, None, None, None, state)

    def _check_responded_existence(self, trace: list, constraint: dict, rules: dict,
                                   concept_name: str, completed: bool) -> CheckerResult:
        act_a, act_b = constraint["activities"]
        activations = []
        for event in trace:
            if event.get(concept_name) == act_a and self._activation_holds(event, rules["activation"]):
                activations.append(event)

        pending = list(activations)
        fulfillments = 0
        for event in trace:
            if not pending:
                break
            if event.get(concept_name) == act_b:
                for activation in list(reversed(pending)):
                    if self._pair_holds(activation, event, rules["correlation"], rules["time"]):
                        pending.remove(activation)
                        fulfillments += 1

        num_pendings = len(pending) if not completed else 0
        num_violations = len(pending) if completed else 0
        num_activations = len(activations)

        if not rules["vacuous_satisfaction"] and num_activations == 0:
            state = self._state_vacuity_zero(completed)
        elif not completed and num_violations > 0:
            state = TraceState.POSSIBLY_VIOLATED
        elif not completed:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED

        return self._as_result(fulfillments, num_violations, num_pendings, num_activations, state)

    def _check_response(self, trace: list, constraint: dict, rules: dict,
                        concept_name: str, completed: bool) -> CheckerResult:
        act_a, act_b = constraint["activities"]
        pending = []
        fulfillments = 0

        for event in trace:
            if event.get(concept_name) == act_a and self._activation_holds(event, rules["activation"]):
                pending.append(event)

            if pending and event.get(concept_name) == act_b:
                for activation in list(reversed(pending)):
                    if self._pair_holds(activation, event, rules["correlation"], rules["time"]):
                        pending.remove(activation)
                        fulfillments += 1

        num_pendings = len(pending) if not completed else 0
        num_violations = len(pending) if completed else 0
        num_activations = fulfillments + num_violations + num_pendings

        if not rules["vacuous_satisfaction"] and num_activations == 0:
            state = self._state_vacuity_zero(completed)
        elif not completed and num_pendings > 0:
            state = TraceState.POSSIBLY_VIOLATED
        elif not completed:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED

        return self._as_result(fulfillments, num_violations, num_pendings, num_activations, state)

    def _check_alternate_response(self, trace: list, constraint: dict, rules: dict,
                                  concept_name: str, completed: bool) -> CheckerResult:
        act_a, act_b = constraint["activities"]
        pending = None
        num_activations = 0
        num_fulfillments = 0

        for event in trace:
            if event.get(concept_name) == act_a and self._activation_holds(event, rules["activation"]):
                pending = event
                num_activations += 1

            if event.get(concept_name) == act_b and pending is not None:
                if self._pair_holds(pending, event, rules["correlation"], rules["time"]):
                    pending = None
                    num_fulfillments += 1

        num_pendings = 1 if (not completed and pending is not None) else 0
        num_violations = num_activations - num_fulfillments - num_pendings

        if not rules["vacuous_satisfaction"] and num_activations == 0:
            state = self._state_vacuity_zero(completed)
        elif not completed and num_violations == 0 and num_pendings > 0:
            state = TraceState.POSSIBLY_VIOLATED
        elif not completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0 or (completed and num_pendings > 0):
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED

        return self._as_result(num_fulfillments, num_violations, num_pendings, num_activations, state)

    def _check_chain_response(self, trace: list, constraint: dict, rules: dict,
                              concept_name: str, completed: bool) -> CheckerResult:
        act_a, act_b = constraint["activities"]
        num_activations = 0
        num_fulfillments = 0
        num_pendings = 0

        for idx, event in enumerate(trace):
            if event.get(concept_name) != act_a or not self._activation_holds(event, rules["activation"]):
                continue

            num_activations += 1
            if idx < len(trace) - 1:
                nxt = trace[idx + 1]
                if nxt.get(concept_name) == act_b and self._pair_holds(event, nxt, rules["correlation"], rules["time"]):
                    num_fulfillments += 1
            elif not completed:
                num_pendings = 1

        num_violations = num_activations - num_fulfillments - num_pendings
        if not rules["vacuous_satisfaction"] and num_activations == 0:
            state = self._state_vacuity_zero(completed)
        elif not completed and num_violations == 0 and num_pendings > 0:
            state = TraceState.POSSIBLY_VIOLATED
        elif not completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0 or (completed and num_pendings > 0):
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED

        return self._as_result(num_fulfillments, num_violations, num_pendings, num_activations, state)

    def _check_precedence(self, trace: list, constraint: dict, rules: dict,
                          concept_name: str, completed: bool) -> CheckerResult:
        act_a, act_b = constraint["activities"]
        seen_a = []
        num_activations = 0
        num_fulfillments = 0

        for event in trace:
            if event.get(concept_name) == act_a:
                seen_a.append(event)

            if event.get(concept_name) == act_b and self._activation_holds(event, rules["activation"]):
                num_activations += 1
                for prev in seen_a:
                    if self._pair_holds(event, prev, rules["correlation"], rules["time"]):
                        num_fulfillments += 1
                        break

        num_violations = num_activations - num_fulfillments
        if not rules["vacuous_satisfaction"] and num_activations == 0:
            state = self._state_vacuity_zero(completed)
        elif not completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED

        return self._as_result(num_fulfillments, num_violations, None, num_activations, state)

    def _check_alternate_precedence(self, trace: list, constraint: dict, rules: dict,
                                    concept_name: str, completed: bool) -> CheckerResult:
        act_a, act_b = constraint["activities"]
        seen_a = []
        num_activations = 0
        num_fulfillments = 0

        for event in trace:
            if event.get(concept_name) == act_a:
                seen_a.append(event)

            if event.get(concept_name) == act_b and self._activation_holds(event, rules["activation"]):
                num_activations += 1
                for prev in seen_a:
                    if self._pair_holds(event, prev, rules["correlation"], rules["time"]):
                        num_fulfillments += 1
                        break
                seen_a = []

        num_violations = num_activations - num_fulfillments
        if not rules["vacuous_satisfaction"] and num_activations == 0:
            state = self._state_vacuity_zero(completed)
        elif not completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED

        return self._as_result(num_fulfillments, num_violations, None, num_activations, state)

    def _check_chain_precedence(self, trace: list, constraint: dict, rules: dict,
                                concept_name: str, completed: bool) -> CheckerResult:
        act_a, act_b = constraint["activities"]
        num_activations = 0
        num_fulfillments = 0

        for idx, event in enumerate(trace):
            if event.get(concept_name) != act_b or not self._activation_holds(event, rules["activation"]):
                continue

            num_activations += 1
            if idx > 0:
                prev = trace[idx - 1]
                if prev.get(concept_name) == act_a and self._pair_holds(event, prev, rules["correlation"], rules["time"]):
                    num_fulfillments += 1

        num_violations = num_activations - num_fulfillments
        if not rules["vacuous_satisfaction"] and num_activations == 0:
            state = self._state_vacuity_zero(completed)
        elif not completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED

        return self._as_result(num_fulfillments, num_violations, None, num_activations, state)

    def _check_not_responded_existence(self, trace: list, constraint: dict, rules: dict,
                                       concept_name: str, completed: bool) -> CheckerResult:
        act_a, act_b = constraint["activities"]
        pending = []
        num_violations = 0

        for event in trace:
            if event.get(concept_name) == act_a and self._activation_holds(event, rules["activation"]):
                pending.append(event)

        for event in trace:
            if not pending:
                break
            if event.get(concept_name) == act_b:
                for activation in list(reversed(pending)):
                    if self._pair_holds(activation, event, rules["correlation"], rules["time"]):
                        pending.remove(activation)
                        num_violations += 1

        num_pendings = len(pending) if not completed else 0
        num_fulfillments = len(pending) if completed else 0
        num_activations = num_fulfillments + num_violations + num_pendings

        if not rules["vacuous_satisfaction"] and num_activations == 0:
            state = self._state_vacuity_zero(completed)
        elif not completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED

        return self._as_result(num_fulfillments, num_violations, num_pendings, num_activations, state)

    def _check_not_response(self, trace: list, constraint: dict, rules: dict,
                            concept_name: str, completed: bool) -> CheckerResult:
        act_a, act_b = constraint["activities"]
        pending = []
        num_violations = 0

        for event in trace:
            if event.get(concept_name) == act_a and self._activation_holds(event, rules["activation"]):
                pending.append(event)

            if pending and event.get(concept_name) == act_b:
                for activation in list(reversed(pending)):
                    if self._pair_holds(activation, event, rules["correlation"], rules["time"]):
                        pending.remove(activation)
                        num_violations += 1

        num_pendings = len(pending) if not completed else 0
        num_fulfillments = len(pending) if completed else 0
        num_activations = num_fulfillments + num_violations + num_pendings

        if not rules["vacuous_satisfaction"] and num_activations == 0:
            state = self._state_vacuity_zero(completed)
        elif not completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED

        return self._as_result(num_fulfillments, num_violations, num_pendings, num_activations, state)

    def _check_not_precedence(self, trace: list, constraint: dict, rules: dict,
                              concept_name: str, completed: bool) -> CheckerResult:
        act_a, act_b = constraint["activities"]
        seen_a = []
        num_activations = 0
        num_violations = 0

        for event in trace:
            if event.get(concept_name) == act_a:
                seen_a.append(event)

            if event.get(concept_name) == act_b and self._activation_holds(event, rules["activation"]):
                num_activations += 1
                for prev in seen_a:
                    if self._pair_holds(event, prev, rules["correlation"], rules["time"]):
                        num_violations += 1
                        break

        num_fulfillments = num_activations - num_violations
        if not rules["vacuous_satisfaction"] and num_activations == 0:
            state = self._state_vacuity_zero(completed)
        elif not completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED

        return self._as_result(num_fulfillments, num_violations, None, num_activations, state)

    def _check_not_chain_precedence(self, trace: list, constraint: dict, rules: dict,
                                    concept_name: str, completed: bool) -> CheckerResult:
        act_a, act_b = constraint["activities"]
        num_activations = 0
        num_violations = 0

        for idx, event in enumerate(trace):
            if event.get(concept_name) != act_b or not self._activation_holds(event, rules["activation"]):
                continue

            num_activations += 1
            if idx > 0:
                prev = trace[idx - 1]
                if prev.get(concept_name) == act_a and self._pair_holds(event, prev, rules["correlation"], rules["time"]):
                    num_violations += 1

        num_fulfillments = num_activations - num_violations
        if not rules["vacuous_satisfaction"] and num_activations == 0:
            state = self._state_vacuity_zero(completed)
        elif not completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED

        return self._as_result(num_fulfillments, num_violations, None, num_activations, state)

    def _check_not_chain_response(self, trace: list, constraint: dict, rules: dict,
                                  concept_name: str, completed: bool) -> CheckerResult:
        act_a, act_b = constraint["activities"]
        num_activations = 0
        num_violations = 0
        num_pendings = 0

        for idx, event in enumerate(trace):
            if event.get(concept_name) != act_a or not self._activation_holds(event, rules["activation"]):
                continue

            num_activations += 1
            if idx < len(trace) - 1:
                nxt = trace[idx + 1]
                if nxt.get(concept_name) == act_b and self._pair_holds(event, nxt, rules["correlation"], rules["time"]):
                    num_violations += 1
            elif not completed:
                num_pendings = 1

        num_fulfillments = num_activations - num_violations - num_pendings
        if not rules["vacuous_satisfaction"] and num_activations == 0:
            state = self._state_vacuity_zero(completed)
        elif not completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        else:
            state = TraceState.SATISFIED

        return self._as_result(num_fulfillments, num_violations, num_pendings, num_activations, state)

    # --- Composite / shortcut templates ---

    @staticmethod
    def _combine_states_and(s1: TraceState, s2: TraceState) -> TraceState:
        """Return the worse of two states (AND semantics)."""
        _PRIORITY = {
            TraceState.VIOLATED: 0,
            TraceState.POSSIBLY_VIOLATED: 1,
            TraceState.POSSIBLY_SATISFIED: 2,
            TraceState.SATISFIED: 3,
        }
        return s1 if _PRIORITY[s1] <= _PRIORITY[s2] else s2

    def _check_succession(self, trace: list, constraint: dict, rules: dict,
                          concept_name: str, completed: bool) -> CheckerResult:
        """Succession = Response AND Precedence."""
        orig_act = rules["activation"]
        orig_corr = rules.get("correlation", "True")
        no_corr = self._cond_parser.parse_data_cond("")

        rules["correlation"] = no_corr
        r_resp = self._check_response(trace, constraint, rules, concept_name, completed)

        rules["activation"] = orig_corr
        rules["correlation"] = no_corr
        r_prec = self._check_precedence(trace, constraint, rules, concept_name, completed)

        rules["activation"] = orig_act
        rules["correlation"] = orig_corr

        state = self._combine_states_and(r_resp.state, r_prec.state)
        total_act = (r_resp.num_activations or 0) + (r_prec.num_activations or 0)
        return self._as_result(None, None, None, total_act or None, state)

    def _check_co_existence(self, trace: list, constraint: dict, rules: dict,
                            concept_name: str, completed: bool) -> CheckerResult:
        """Co-Existence = RespondedExistence[A,B] AND RespondedExistence[B,A]."""
        orig_act = rules["activation"]
        orig_corr = rules.get("correlation", "True")
        orig_activities = constraint["activities"]
        no_corr = self._cond_parser.parse_data_cond("")

        rules["correlation"] = no_corr
        r1 = self._check_responded_existence(trace, constraint, rules, concept_name, completed)

        rules["activation"] = orig_corr
        constraint["activities"] = [orig_activities[1], orig_activities[0]]
        r2 = self._check_responded_existence(trace, constraint, rules, concept_name, completed)

        rules["activation"] = orig_act
        rules["correlation"] = orig_corr
        constraint["activities"] = orig_activities

        state = self._combine_states_and(r1.state, r2.state)
        total_act = (r1.num_activations or 0) + (r2.num_activations or 0)
        return self._as_result(None, None, None, total_act or None, state)

    def _check_alternate_succession(self, trace: list, constraint: dict, rules: dict,
                                    concept_name: str, completed: bool) -> CheckerResult:
        """Alternate Succession = Alternate Response AND Alternate Precedence."""
        orig_act = rules["activation"]
        orig_corr = rules.get("correlation", "True")
        no_corr = self._cond_parser.parse_data_cond("")

        rules["correlation"] = no_corr
        r_resp = self._check_alternate_response(trace, constraint, rules, concept_name, completed)

        rules["activation"] = orig_corr
        rules["correlation"] = no_corr
        r_prec = self._check_alternate_precedence(trace, constraint, rules, concept_name, completed)

        rules["activation"] = orig_act
        rules["correlation"] = orig_corr

        state = self._combine_states_and(r_resp.state, r_prec.state)
        total_act = (r_resp.num_activations or 0) + (r_prec.num_activations or 0)
        return self._as_result(None, None, None, total_act or None, state)

    def _check_chain_succession(self, trace: list, constraint: dict, rules: dict,
                                concept_name: str, completed: bool) -> CheckerResult:
        """Chain Succession = Chain Response AND Chain Precedence."""
        orig_act = rules["activation"]
        orig_corr = rules.get("correlation", "True")
        no_corr = self._cond_parser.parse_data_cond("")

        rules["correlation"] = no_corr
        r_resp = self._check_chain_response(trace, constraint, rules, concept_name, completed)

        rules["activation"] = orig_corr
        rules["correlation"] = no_corr
        r_prec = self._check_chain_precedence(trace, constraint, rules, concept_name, completed)

        rules["activation"] = orig_act
        rules["correlation"] = orig_corr

        state = self._combine_states_and(r_resp.state, r_prec.state)
        total_act = (r_resp.num_activations or 0) + (r_prec.num_activations or 0)
        return self._as_result(None, None, None, total_act or None, state)

    def _check_not_succession(self, trace: list, constraint: dict, rules: dict,
                              concept_name: str, completed: bool) -> CheckerResult:
        """Not Succession = Not Response (if A occurs, B must not follow)."""
        orig_corr = rules.get("correlation", "True")
        no_corr = self._cond_parser.parse_data_cond("")

        rules["correlation"] = no_corr
        result = self._check_not_response(trace, constraint, rules, concept_name, completed)

        rules["correlation"] = orig_corr
        return result

    def _check_not_co_existence(self, trace: list, constraint: dict, rules: dict,
                                concept_name: str, completed: bool) -> CheckerResult:
        """Not Co-Existence = mutual exclusion: A and B cannot both occur.

        Implemented directly because sub-checker vacuity handling does not
        match composite semantics.
        """
        act_a, act_b = constraint["activities"]
        act_cond_a = rules["activation"]
        act_cond_b = rules.get("correlation", "True")
        ref_event = trace[0] if trace else None

        a_occurs = False
        b_occurs = False

        for event in trace:
            if not a_occurs and event.get(concept_name) == act_a:
                if self._activation_holds_with_time(event, act_cond_a, rules["time"], ref_event):
                    a_occurs = True
            if not b_occurs and event.get(concept_name) == act_b:
                if self._activation_holds_with_time(event, act_cond_b, rules["time"], ref_event):
                    b_occurs = True
            if a_occurs and b_occurs:
                break

        num_activations = (1 if a_occurs else 0) + (1 if b_occurs else 0)

        if not rules["vacuous_satisfaction"] and num_activations == 0:
            state = self._state_vacuity_zero(completed)
        elif a_occurs and b_occurs:
            state = TraceState.VIOLATED
        elif not completed:
            state = TraceState.POSSIBLY_SATISFIED
        else:
            state = TraceState.SATISFIED

        return self._as_result(None, None, None, num_activations, state)

    def _check_not_chain_succession(self, trace: list, constraint: dict, rules: dict,
                                    concept_name: str, completed: bool) -> CheckerResult:
        """Not Chain Succession = Not Chain Response."""
        orig_corr = rules.get("correlation", "True")
        no_corr = self._cond_parser.parse_data_cond("")

        rules["correlation"] = no_corr
        result = self._check_not_chain_response(trace, constraint, rules, concept_name, completed)

        rules["correlation"] = orig_corr
        return result

    def _build_obligations(self, model: DeclareModel,
                           results: List[CheckerResult]) -> List[tuple[str, tuple[str, ...], bool] | None]:
        obligations: List[tuple[str, tuple[str, ...], bool] | None] = []
        for idx, constraint in enumerate(model.constraints):
            template_key = self._template_dispatch_key(constraint["template"])
            activities = tuple(constraint.get("activities", []))

            num_activations = results[idx].num_activations
            if num_activations is None or num_activations <= 0:
                obligations.append(None)
                continue

            family = None
            polarity = None
            if template_key == DeclareModelTemplate.RESPONSE.templ_str:
                family, polarity = "response", True
            elif template_key == DeclareModelTemplate.NOT_RESPONSE.templ_str:
                family, polarity = "response", False
            elif template_key == DeclareModelTemplate.CHAIN_RESPONSE.templ_str:
                family, polarity = "chain_response", True
            elif template_key == DeclareModelTemplate.NOT_CHAIN_RESPONSE.templ_str:
                family, polarity = "chain_response", False
            elif template_key == DeclareModelTemplate.RESPONDED_EXISTENCE.templ_str:
                family, polarity = "responded_existence", True
            elif template_key == DeclareModelTemplate.NOT_RESPONDED_EXISTENCE.templ_str:
                family, polarity = "responded_existence", False
            elif template_key == DeclareModelTemplate.PRECEDENCE.templ_str:
                family, polarity = "precedence", True
            elif template_key == DeclareModelTemplate.NOT_PRECEDENCE.templ_str:
                family, polarity = "precedence", False
            elif template_key == DeclareModelTemplate.CHAIN_PRECEDENCE.templ_str:
                family, polarity = "chain_precedence", True
            elif template_key == DeclareModelTemplate.NOT_CHAIN_PRECEDENCE.templ_str:
                family, polarity = "chain_precedence", False
            elif template_key == DeclareModelTemplate.SUCCESSION.templ_str:
                family, polarity = "response", True
            elif template_key == DeclareModelTemplate.NOT_SUCCESSION.templ_str:
                family, polarity = "response", False
            elif template_key == DeclareModelTemplate.CO_EXISTENCE.templ_str:
                family, polarity = "responded_existence", True
            elif template_key == DeclareModelTemplate.NOT_CO_EXISTENCE.templ_str:
                family, polarity = "responded_existence", False
            elif template_key == DeclareModelTemplate.ALTERNATE_SUCCESSION.templ_str:
                family, polarity = "response", True
            elif template_key == DeclareModelTemplate.CHAIN_SUCCESSION.templ_str:
                family, polarity = "chain_response", True
            elif template_key == DeclareModelTemplate.NOT_CHAIN_SUCCESSION.templ_str:
                family, polarity = "chain_response", False

            if family is None:
                obligations.append(None)
                continue

            if polarity is None:
                obligations.append(None)
                continue

            obligations.append((family, activities, polarity))

        return obligations
