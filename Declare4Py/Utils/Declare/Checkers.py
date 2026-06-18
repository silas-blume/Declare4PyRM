from __future__ import annotations

from abc import ABC
from datetime import timedelta
from math import ceil
from typing import Callable, Dict, List, Optional

from Declare4Py.D4PyEventLog import D4PyEventLog
from Declare4Py.ProcessModels.DeclareModel import DeclareModel
from Declare4Py.ProcessModels.DeclareModel import DeclareModelConditionParserUtility, DeclareModelTemplate
from Declare4Py.Utils.Declare.TraceStates import TraceState
from Declare4Py.Utils.Declare.predicate_loader import DataPredicate, resolve_predicates


class ConstraintChecker:

    def __init__(
        self,
        predicate_file_path: Optional[str] = None,
        predicate_functions: Optional[Dict[str, DataPredicate]] = None,
    ):
        self._predicate_functions: Dict[str, DataPredicate] = resolve_predicates(
            predicate_file_path=predicate_file_path,
            predicate_functions=predicate_functions,
        )

    def check_trace_conformance(self, trace: List[dict], decl_model: DeclareModel, consider_vacuity: bool = False,
                                concept_name: str = "concept:name", completed: bool = True) -> List[CheckerResult]:
        """
        Checks whether the constraints are fulfillment, violation, pendings, activations etc

        Parameters
        ----------
        :param bool consider_vacuity: True means that vacuously satisfied traces are considered as satisfied, violated otherwise
        :param d4pyEventLog trace: log
        :param DeclareModel decl_model: Process mining model
        Args:
            concept_name:
            concept_name:
            completed:
        """

        # Set containing all constraints that raised SyntaxError in checker functions
        rules = {"vacuous_satisfaction": consider_vacuity}
        error_constraint_set = set()
        model: DeclareModel = decl_model
        trace_results = []
        for idx, constraint in enumerate(model.constraints):
            constraint_str = model.serialized_constraints[idx]
            rules["activation"] = constraint['condition'][0]
            if constraint['template'].supports_cardinality:
                rules["n"] = constraint['n']
            if constraint['template'].is_binary:
                rules["correlation"] = constraint['condition'][1]
            rules["time"] = constraint['condition'][-1]  # time condition is always at last position
            try:
                checker = TemplateConstraintChecker(
                    trace,
                    completed,
                    constraint['activities'],
                    rules,
                    concept_name,
                    self._predicate_functions,
                )
                template_fn = checker.get_template(constraint['template'])
                if template_fn is None:
                    continue
                trace_results.append(template_fn())
            except SyntaxError:
                # TODO: use python logger
                if constraint_str not in error_constraint_set:
                    error_constraint_set.add(constraint_str)
                    print('Condition not properly formatted for constraint "' + constraint_str + '".')
        return trace_results

    def constraint_checking_with_support(self, constraint: dict, event_log: D4PyEventLog, consider_vacuity: bool,
                                         min_support: float) -> bool:
        """
        Check wheter a constraint is satisfied in a log up to a given minimum support
        Args:
            consider_vacuity:
            event_log:
            min_support:
            constraint:

        Returns:

        """
        # Fake model composed by a single constraint
        tmp_model = DeclareModel()
        tmp_model.constraints.append(constraint)
        tmp_model.set_constraints()
        sat_ctr = 0
        concept_name = event_log.activity_key if event_log.activity_key is not None else "concept:name"
        log_length = event_log.get_length()

        for i, trace in enumerate(event_log.get_log()):
            trc_res = self.check_trace_conformance(trace, tmp_model, consider_vacuity, concept_name)
            if not trc_res:  # Occurring when constraint data conditions are formatted bad
                break
            # constraint_str, checker_res = next(iter(trc_res.items()))  # trc_res will always have only one element inside
            checker_res = trc_res[0]
            if checker_res.state == TraceState.SATISFIED:
                sat_ctr += 1
                # If the constraint is already above the minimum support, return it directly
                if sat_ctr / log_length >= min_support:
                    return True #constraint_str
            # If there aren't enough more traces to reach the minimum support, return nothing
            if log_length - (i + 1) < ceil(log_length * min_support) - sat_ctr:
                return False # None
        return False # None

class TemplateConstraintChecker(ABC):

    def __init__(self, traces: List[dict], completed: bool, activities: List[str], rules: dict,
                 concept_name: str = "concept:name",
                 predicate_functions: Optional[Dict[str, DataPredicate]] = None):
        self.declare_parser_utility = DeclareModelConditionParserUtility()
        self.traces: List[dict] = traces
        self.completed: bool = completed
        self.activities: List[str] = activities
        self.rules: dict = rules
        self.concept_name: str = concept_name
        self._eval_globals: Dict[str, object] = {'__builtins__': None}
        if predicate_functions:
            self._eval_globals.update(predicate_functions)

    def get_template(self, template: DeclareModelTemplate) -> Optional[Callable[[], CheckerResult]]:
        """
        We have the classes with each template constraint checker and we invoke them dynamically
        and they check the result on given parameters
        Parameters
        ----------
        template: name of the declared model template
        traces
        completed
        activities: activities of declare model template which should be checked. Can be one or two activities
        rules: dict. conditions of template and 'n' for unary templates which represents 'n' times

        Returns
        -------

        """

        template_checker_name = f"mp{template.templ_str.replace(' ', '').replace('-', '')}"
        try:
            return getattr(self, template_checker_name)
        except AttributeError:
            print(f"The checker function for template {template.templ_str} has not been implemented yet.")
            return None

    @staticmethod
    def _require_state(state: Optional[TraceState]) -> TraceState:
        if state is None:
            raise RuntimeError("Internal error: checker state was not resolved.")
        return state

    def mpChoice(self) -> CheckerResult:
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])
        a_or_b_occurs = False
        for A in self.traces:
            if A[self.concept_name] == self.activities[0] or A[self.concept_name] == self.activities[1]:
                locl = {'A': A, 'T': self.traces[0], 'timedelta': timedelta, 'abs': abs, 'float': float}
                if eval(activation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                    a_or_b_occurs = True
                    break
        state = None
        if not self.completed and not a_or_b_occurs:
            state = TraceState.POSSIBLY_VIOLATED
        elif self.completed and not a_or_b_occurs:
            state = TraceState.VIOLATED
        elif a_or_b_occurs:
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=None, num_violations=None, num_pendings=None, num_activations=None,
                             state=self._require_state(state))

    def mpExclusiveChoice(self):
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])
        a_occurs = False
        b_occurs = False
        for A in self.traces:
            locl = {'A': A, 'T': self.traces[0], 'timedelta': timedelta, 'abs': abs, 'float': float}
            if not a_occurs and A[self.concept_name] == self.activities[0]:
                if eval(activation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                    a_occurs = True
            if not b_occurs and A[self.concept_name] == self.activities[1]:
                if eval(activation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                    b_occurs = True
            if a_occurs and b_occurs:
                break
        state = None
        if not self.completed and (not a_occurs and not b_occurs):
            state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and (a_occurs ^ b_occurs):
            state = TraceState.POSSIBLY_SATISFIED
        elif (a_occurs and b_occurs) or (self.completed and (not a_occurs and not b_occurs)):
            state = TraceState.VIOLATED
        elif self.completed and (a_occurs ^ b_occurs):
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=None, num_violations=None, num_pendings=None, num_activations=None,
                             state=self._require_state(state))

    """
        mp-existence constraint checker
        Description: The future constraining constraint existence(n, a) indicates that
        event a must occur at least n-times in the trace.
    """
    def mpExistence(self):
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])
        num_activations = 0
        for A in self.traces:
            if A[self.concept_name] == self.activities[0]:
                locl = {'A': A, 'T': self.traces[0], 'timedelta': timedelta, 'abs': abs, 'float': float}
                if eval(activation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                    num_activations += 1
        n = self.rules["n"]
        state = None
        if not self.completed and num_activations < n:
            state = TraceState.POSSIBLY_VIOLATED
        elif self.completed and num_activations < n:
            state = TraceState.VIOLATED
        elif num_activations >= n:
            state = TraceState.SATISFIED
        return CheckerResult(num_fulfillments=None, num_violations=None, num_pendings=None, num_activations=None,
                             state=self._require_state(state))

    """
        mp-absence constraint checker
        Description: The future constraining constraint absence(n + 1, a) indicates that
        event a may occur at most n − times in the trace.
    """
    def mpAbsence(self):
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])

        num_activations = 0
        for A in self.traces:
            if A[self.concept_name] == self.activities[0]:
                locl = {'A': A, 'T': self.traces[0], 'timedelta': timedelta, 'abs': abs, 'float': float}
                if eval(activation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                    num_activations += 1

        n = self.rules["n"]
        state = None
        if not self.completed and num_activations < n:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_activations >= n:
            state = TraceState.VIOLATED
        elif self.completed and num_activations < n:
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=None, num_violations=None, num_pendings=None, num_activations=None,
                             state=self._require_state(state))

    """
        mp-init constraint checker
        Description: The future constraining constraint init(e) indicates
        that event e is the first event that occurs in the trace.
    """
    def mpInit(self):
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])

        state = TraceState.VIOLATED
        if self.traces[0][self.concept_name] == self.activities[0]:
            locl = {'A': self.traces[0]}
            if eval(activation_rules, self._eval_globals, locl):
                state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=None, num_violations=None, num_pendings=None, num_activations=None,
                             state=self._require_state(state))

    """
        mp-init constraint checker
        Description: The future constraining constraint init(e) indicates
        that event e is the first event that occurs in the trace.
    """
    def mpEnd(self):
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])

        state = TraceState.VIOLATED
        if self.traces[-1][self.concept_name] == self.activities[0]:
            locl = {'A': self.traces[-1]}
            if eval(activation_rules, self._eval_globals, locl):
                state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=None, num_violations=None, num_pendings=None, num_activations=None,
                             state=self._require_state(state))

    """
        mp-exactly constraint checker
    """
    def mpExactly(self):
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])
        num_activations = 0
        for A in self.traces:
            if A[self.concept_name] == self.activities[0]:
                locl = {'A': A, 'T': self.traces[0], 'timedelta': timedelta, 'abs': abs, 'float': float}
                if eval(activation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                    num_activations += 1
        n = self.rules["n"]
        state = None
        if not self.completed and num_activations < n:
            state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_activations == n:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_activations > n or (self.completed and num_activations < n):
            state = TraceState.VIOLATED
        elif self.completed and num_activations == n:
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=None, num_violations=None, num_pendings=None, num_activations=None,
                             state=self._require_state(state))

    # mp-responded-existence constraint checker
    # Description:
    # The future constraining and history-based constraint
    # respondedExistence(a, b) indicates that, if event a occurs in the trace
    # then event b occurs in the trace as well.
    # Event a activates the constraint.
    def mpRespondedExistence(self):
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        correlation_rules = self.declare_parser_utility.parse_data_cond(self.rules["correlation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])

        pendings = []
        num_fulfillments = 0
        num_violations = 0
        num_pendings = 0

        for event in self.traces:
            if event[self.concept_name] == self.activities[0]:
                locl = {'A': event}
                if eval(activation_rules, self._eval_globals, locl):
                    pendings.append(event)

        for event in self.traces:
            if not pendings:
                break

            if event[self.concept_name] == self.activities[1]:
                for A in reversed(pendings):
                    locl = {'A': A, 'T': event, 'timedelta': timedelta, 'abs': abs, 'float': float}
                    if eval(correlation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                        pendings.remove(A)
                        num_fulfillments += 1

        if self.completed:
            num_violations = len(pendings)
        else:
            num_pendings = len(pendings)

        num_activations = num_fulfillments + num_violations + num_pendings
        vacuous_satisfaction = self.rules["vacuous_satisfaction"]
        state = None

        if not vacuous_satisfaction and num_activations == 0:
            if self.completed:
                state = TraceState.VIOLATED
            else:
                state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_violations > 0:
            state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif self.completed and num_violations > 0:
            state = TraceState.VIOLATED
        elif self.completed and num_violations == 0:
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=num_fulfillments, num_violations=num_violations,
                             num_pendings=num_pendings, num_activations=num_activations, state=self._require_state(state))

    def mpResponse(self):
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        correlation_rules = self.declare_parser_utility.parse_data_cond(self.rules["correlation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])

        pendings = []
        num_fulfillments = 0
        num_violations = 0
        num_pendings = 0

        for event in self.traces:
            if event[self.concept_name] == self.activities[0]:
                locl = {'A': event}
                if eval(activation_rules, self._eval_globals, locl):
                    pendings.append(event)

            if pendings and event[self.concept_name] == self.activities[1]:
                for A in reversed(pendings):
                    locl = {'A': A, 'T': event, 'timedelta': timedelta, 'abs': abs, 'float': float}
                    if eval(correlation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                        pendings.remove(A)
                        num_fulfillments += 1

        if self.completed:
            num_violations = len(pendings)
        else:
            num_pendings = len(pendings)

        num_activations = num_fulfillments + num_violations + num_pendings
        vacuous_satisfaction = self.rules["vacuous_satisfaction"]
        state = None

        if not vacuous_satisfaction and num_activations == 0:
            if self.completed:
                state = TraceState.VIOLATED
            else:
                state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_pendings > 0:
            state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_pendings == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif self.completed and num_violations > 0:
            state = TraceState.VIOLATED
        elif self.completed and num_violations == 0:
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=num_fulfillments, num_violations=num_violations,
                             num_pendings=num_pendings, num_activations=num_activations, state=self._require_state(state))

    # mp-alternate-response constraint checker
    # Description:
    # The future constraining constraint alternateResponse(a, b) indicates that
    # each time event a occurs in the trace then event b occurs afterwards
    # before event a recurs.
    # Event a activates the constraint.
    def mpAlternateResponse(self):
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        correlation_rules = self.declare_parser_utility.parse_data_cond(self.rules["correlation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])

        pending = None
        num_activations = 0
        num_fulfillments = 0
        num_pendings = 0

        for event in self.traces:
            if event[self.concept_name] == self.activities[0]:
                locl = {'A': event}
                if eval(activation_rules, self._eval_globals, locl):
                    pending = event
                    num_activations += 1

            if event[self.concept_name] == self.activities[1] and pending is not None:
                locl = {'A': pending, 'T': event, 'timedelta': timedelta, 'abs': abs, 'float': float}
                if eval(correlation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                    pending = None
                    num_fulfillments += 1

        if not self.completed and pending is not None:
            num_pendings = 1

        num_violations = num_activations - num_fulfillments - num_pendings
        vacuous_satisfaction = self.rules["vacuous_satisfaction"]
        state = None

        if not vacuous_satisfaction and num_activations == 0:
            if self.completed:
                state = TraceState.VIOLATED
            else:
                state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_violations == 0 and num_pendings > 0:
            state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_violations == 0 and num_pendings == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0 or (self.completed and num_pendings > 0):
            state = TraceState.VIOLATED
        elif self.completed and num_violations == 0 and num_pendings == 0:
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=num_fulfillments, num_violations=num_violations,
                             num_pendings=num_pendings, num_activations=num_activations, state=self._require_state(state))

    def mpChainResponse(self):
        """
        The future constraining constraint chain_response(a, b) indicates that, each time event a occurs in the trace,
        event b occurs immediately afterwards. Event a activates the constraint.
        Returns:

        """
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        correlation_rules = self.declare_parser_utility.parse_data_cond(self.rules["correlation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])

        num_activations = 0
        num_fulfillments = 0
        num_pendings = 0

        for index, event in enumerate(self.traces):

            if event[self.concept_name] == self.activities[0]:
                locl = {'A': event}

                if eval(activation_rules, self._eval_globals, locl):
                    num_activations += 1

                    if index < len(self.traces) - 1:
                        if self.traces[index + 1][self.concept_name] == self.activities[1]:
                            locl = {'A': event, 'T': self.traces[index + 1], 'timedelta': timedelta, 'abs': abs,
                                    'float': float}
                            if eval(correlation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                                num_fulfillments += 1
                    else:
                        if not self.completed:
                            num_pendings = 1

        num_violations = num_activations - num_fulfillments - num_pendings
        vacuous_satisfaction = self.rules["vacuous_satisfaction"]
        state = None

        if not vacuous_satisfaction and num_activations == 0:
            if self.completed:
                state = TraceState.VIOLATED
            else:
                state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_violations == 0 and num_pendings > 0:
            state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_violations == 0 and num_pendings == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0 or (self.completed and num_pendings > 0):
            state = TraceState.VIOLATED
        elif self.completed and num_violations == 0 and num_pendings == 0:
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=num_fulfillments, num_violations=num_violations,
                             num_pendings=num_pendings, num_activations=num_activations, state=self._require_state(state))

    def mpPrecedence(self):
        """
        The history-based constraint precedence(a,b) indicates that event b occurs only in the trace, if preceded by a.
        Event b activates the constraint.
        Returns:

        """
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        correlation_rules = self.declare_parser_utility.parse_data_cond(self.rules["correlation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])

        num_activations = 0
        num_fulfillments = 0
        Ts = []

        for event in self.traces:
            if event[self.concept_name] == self.activities[0]:
                Ts.append(event)

            if event[self.concept_name] == self.activities[1]:
                locl = {'A': event}

                if eval(activation_rules, self._eval_globals, locl):
                    num_activations += 1

                    for T in Ts:
                        locl = {'A': event, 'T': T, 'timedelta': timedelta, 'abs': abs, 'float': float}
                        if eval(correlation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                            num_fulfillments += 1
                            break

        num_violations = num_activations - num_fulfillments
        vacuous_satisfaction = self.rules["vacuous_satisfaction"]
        state = None

        if not vacuous_satisfaction and num_activations == 0:
            if self.completed:
                state = TraceState.VIOLATED
            else:
                state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        elif self.completed and num_violations == 0:
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=num_fulfillments, num_violations=num_violations, num_pendings=None,
                             num_activations=num_activations, state=self._require_state(state))

    def mpAlternatePrecedence(self):
        """
        The history-based constraint alternatePrecedence(a, b) indicates that each time event b occurs in the trace
        it is preceded by event a and no other event b can recur in between. Event b activates the constraint.
        Returns:

        """
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        correlation_rules = self.declare_parser_utility.parse_data_cond(self.rules["correlation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])

        num_activations = 0
        num_fulfillments = 0
        Ts = []

        for event in self.traces:
            if event[self.concept_name] == self.activities[0]:
                Ts.append(event)

            if event[self.concept_name] == self.activities[1]:
                locl = {'A': event}
                if eval(activation_rules, self._eval_globals, locl):
                    num_activations += 1
                    for T in Ts:
                        locl = {'A': event, 'T': T, 'timedelta': timedelta, 'abs': abs, 'float': float}
                        if eval(correlation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                            num_fulfillments += 1
                            break
                    Ts = []
        num_violations = num_activations - num_fulfillments
        vacuous_satisfaction = self.rules["vacuous_satisfaction"]
        state = None
        if not vacuous_satisfaction and num_activations == 0:
            if self.completed:
                state = TraceState.VIOLATED
            else:
                state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        elif self.completed and num_violations == 0:
            state = TraceState.SATISFIED
        return CheckerResult(num_fulfillments=num_fulfillments, num_violations=num_violations, num_pendings=None,
                             num_activations=num_activations, state=self._require_state(state))

    def mpChainPrecedence(self):
        """
        The history-based constraint chain_precedence(a, b) indicates that, each time event b occurs in the trace,
        event a occurs immediately beforehand. Event b activates the constraint.
        Returns:

        """
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        correlation_rules = self.declare_parser_utility.parse_data_cond(self.rules["correlation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])

        num_activations = 0
        num_fulfillments = 0

        for index, event in enumerate(self.traces):
            if event[self.concept_name] == self.activities[1]:
                locl = {'A': event}

                if eval(activation_rules, self._eval_globals, locl):
                    num_activations += 1

                    if index != 0 and self.traces[index - 1][self.concept_name] == self.activities[0]:
                        locl = {'A': event, 'T': self.traces[index - 1], 'timedelta': timedelta, 'abs': abs,
                                'float': float}
                        if eval(correlation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                            num_fulfillments += 1

        num_violations = num_activations - num_fulfillments
        vacuous_satisfaction = self.rules["vacuous_satisfaction"]
        state = None

        if not vacuous_satisfaction and num_activations == 0:
            if self.completed:
                state = TraceState.VIOLATED
            else:
                state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        elif self.completed and num_violations == 0:
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=num_fulfillments, num_violations=num_violations, num_pendings=None,
                             num_activations=num_activations, state=self._require_state(state))

    def mpNotRespondedExistence(self):
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        correlation_rules = self.declare_parser_utility.parse_data_cond(self.rules["correlation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])

        pendings = []
        num_fulfillments = 0
        num_violations = 0
        num_pendings = 0

        for event in self.traces:
            if event[self.concept_name] == self.activities[0]:
                locl = {'A': event}
                if eval(activation_rules, self._eval_globals, locl):
                    pendings.append(event)

        for event in self.traces:
            if not pendings:
                break

            if event[self.concept_name] == self.activities[1]:
                for A in reversed(pendings):
                    locl = {'A': A, 'T': event, 'timedelta': timedelta, 'abs': abs, 'float': float}
                    if eval(correlation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                        pendings.remove(A)
                        num_violations += 1

        if self.completed:
            num_fulfillments = len(pendings)
        else:
            num_pendings = len(pendings)

        num_activations = num_fulfillments + num_violations + num_pendings
        vacuous_satisfaction = self.rules["vacuous_satisfaction"]
        state = None

        if not vacuous_satisfaction and num_activations == 0:
            if self.completed:
                state = TraceState.VIOLATED
            else:
                state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        elif self.completed and num_violations == 0:
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=num_fulfillments, num_violations=num_violations,
                             num_pendings=num_pendings, num_activations=num_activations, state=self._require_state(state))

    def mpNotResponse(self):
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        correlation_rules = self.declare_parser_utility.parse_data_cond(self.rules["correlation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])

        pendings = []
        num_fulfillments = 0
        num_violations = 0
        num_pendings = 0

        for event in self.traces:
            if event[self.concept_name] == self.activities[0]:
                locl = {'A': event}
                if eval(activation_rules, self._eval_globals, locl):
                    pendings.append(event)

            if pendings and event[self.concept_name] == self.activities[1]:
                for A in reversed(pendings):
                    locl = {'A': A, 'T': event, 'timedelta': timedelta, 'abs': abs, 'float': float}
                    if eval(correlation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                        pendings.remove(A)
                        num_violations += 1

        if self.completed:
            num_fulfillments = len(pendings)
        else:
            num_pendings = len(pendings)

        num_activations = num_fulfillments + num_violations + num_pendings
        vacuous_satisfaction = self.rules["vacuous_satisfaction"]
        state = None

        if not vacuous_satisfaction and num_activations == 0:
            if self.completed:
                state = TraceState.VIOLATED
            else:
                state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        elif self.completed and num_violations == 0:
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=num_fulfillments, num_violations=num_violations,
                             num_pendings=num_pendings, num_activations=num_activations, state=self._require_state(state))

    def mpNotPrecedence(self):
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        correlation_rules = self.declare_parser_utility.parse_data_cond(self.rules["correlation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])

        num_activations = 0
        num_violations = 0
        Ts = []

        for event in self.traces:
            if event[self.concept_name] == self.activities[0]:
                Ts.append(event)

            if event[self.concept_name] == self.activities[1]:
                locl = {'A': event}

                if eval(activation_rules, self._eval_globals, locl):
                    num_activations += 1

                    for T in Ts:
                        locl = {'A': event, 'T': T, 'timedelta': timedelta, 'abs': abs, 'float': float}
                        if eval(correlation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                            num_violations += 1
                            break

        num_fulfillments = num_activations - num_violations
        vacuous_satisfaction = self.rules["vacuous_satisfaction"]
        state = None

        if not vacuous_satisfaction and num_activations == 0:
            if self.completed:
                state = TraceState.VIOLATED
            else:
                state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        elif self.completed and num_violations == 0:
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=num_fulfillments, num_violations=num_violations, num_pendings=None,
                             num_activations=num_activations, state=self._require_state(state))

    def mpNotChainPrecedence(self):
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        correlation_rules = self.declare_parser_utility.parse_data_cond(self.rules["correlation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])
        num_activations = 0
        num_violations = 0

        for index, event in enumerate(self.traces):

            if event[self.concept_name] == self.activities[1]:
                locl = {'A': event}

                if eval(activation_rules, self._eval_globals, locl):
                    num_activations += 1

                    if index != 0 and self.traces[index - 1][self.concept_name] == self.activities[0]:
                        locl = {'A': event, 'T': self.traces[index - 1], 'timedelta': timedelta, 'abs': abs,
                                'float': float}
                        if eval(correlation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                            num_violations += 1

        num_fulfillments = num_activations - num_violations
        vacuous_satisfaction = self.rules["vacuous_satisfaction"]
        state = None

        if not vacuous_satisfaction and num_activations == 0:
            if self.completed:
                state = TraceState.VIOLATED
            else:
                state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        elif self.completed and num_violations == 0:
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=num_fulfillments, num_violations=num_violations, num_pendings=None,
                             num_activations=num_activations, state=self._require_state(state))

    def mpNotChainResponse(self):
        activation_rules = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        correlation_rules = self.declare_parser_utility.parse_data_cond(self.rules["correlation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])
        num_activations = 0
        num_violations = 0
        num_pendings = 0

        for index, event in enumerate(self.traces):

            if event[self.concept_name] == self.activities[0]:
                locl = {'A': event}

                if eval(activation_rules, self._eval_globals, locl):
                    num_activations += 1

                    if index < len(self.traces) - 1:
                        if self.traces[index + 1][self.concept_name] == self.activities[1]:
                            locl = {'A': event, 'T': self.traces[index + 1], 'timedelta': timedelta, 'abs': abs,
                                    'float': float}
                            if eval(correlation_rules, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                                num_violations += 1
                    else:
                        if not self.completed:
                            num_pendings = 1

        num_fulfillments = num_activations - num_violations - num_pendings
        vacuous_satisfaction = self.rules["vacuous_satisfaction"]
        state = None

        if not vacuous_satisfaction and num_activations == 0:
            if self.completed:
                state = TraceState.VIOLATED
            else:
                state = TraceState.POSSIBLY_VIOLATED
        elif not self.completed and num_violations == 0:
            state = TraceState.POSSIBLY_SATISFIED
        elif num_violations > 0:
            state = TraceState.VIOLATED
        elif self.completed and num_violations == 0:
            state = TraceState.SATISFIED

        return CheckerResult(num_fulfillments=num_fulfillments, num_violations=num_violations,
                             num_pendings=num_pendings, num_activations=num_activations, state=self._require_state(state))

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

    def mpSuccession(self):
        """Succession[A,B] = Response[A,B] AND Precedence[A,B].

        For shortcut templates, rules["correlation"] holds the second
        activation condition (condB), not a correlation condition.
        """
        orig_act = self.rules["activation"]
        orig_corr = self.rules["correlation"]

        # Response[A,B]: activation=condA, no correlation
        self.rules["correlation"] = ""
        r_response = self.mpResponse()

        # Precedence[A,B]: activation=condB, no correlation
        self.rules["activation"] = orig_corr
        self.rules["correlation"] = ""
        r_precedence = self.mpPrecedence()

        self.rules["activation"] = orig_act
        self.rules["correlation"] = orig_corr

        state = self._combine_states_and(r_response.state, r_precedence.state)
        return CheckerResult(None, None, None, None, state)

    def mpCoExistence(self):
        """Co-Existence[A,B] = RespondedExistence[A,B] AND RespondedExistence[B,A]."""
        orig_act = self.rules["activation"]
        orig_corr = self.rules["correlation"]
        orig_activities = self.activities

        # RespondedExistence[A,B]: activation=condA, no correlation
        self.rules["correlation"] = ""
        r1 = self.mpRespondedExistence()

        # RespondedExistence[B,A]: activation=condB, no correlation, swapped activities
        self.rules["activation"] = orig_corr
        self.activities = [orig_activities[1], orig_activities[0]]
        r2 = self.mpRespondedExistence()

        self.rules["activation"] = orig_act
        self.rules["correlation"] = orig_corr
        self.activities = orig_activities

        state = self._combine_states_and(r1.state, r2.state)
        return CheckerResult(None, None, None, None, state)

    def mpAlternateSuccession(self):
        """Alternate Succession[A,B] = Alternate Response[A,B] AND Alternate Precedence[A,B]."""
        orig_act = self.rules["activation"]
        orig_corr = self.rules["correlation"]

        self.rules["correlation"] = ""
        r_response = self.mpAlternateResponse()

        self.rules["activation"] = orig_corr
        self.rules["correlation"] = ""
        r_precedence = self.mpAlternatePrecedence()

        self.rules["activation"] = orig_act
        self.rules["correlation"] = orig_corr

        state = self._combine_states_and(r_response.state, r_precedence.state)
        return CheckerResult(None, None, None, None, state)

    def mpChainSuccession(self):
        """Chain Succession[A,B] = Chain Response[A,B] AND Chain Precedence[A,B]."""
        orig_act = self.rules["activation"]
        orig_corr = self.rules["correlation"]

        self.rules["correlation"] = ""
        r_response = self.mpChainResponse()

        self.rules["activation"] = orig_corr
        self.rules["correlation"] = ""
        r_precedence = self.mpChainPrecedence()

        self.rules["activation"] = orig_act
        self.rules["correlation"] = orig_corr

        state = self._combine_states_and(r_response.state, r_precedence.state)
        return CheckerResult(None, None, None, None, state)

    def mpNotSuccession(self):
        """Not Succession[A,B] = Not Response[A,B] (if A occurs, B must not follow)."""
        orig_corr = self.rules["correlation"]
        self.rules["correlation"] = ""
        result = self.mpNotResponse()
        self.rules["correlation"] = orig_corr
        return result

    def mpNotCoExistence(self):
        """Not Co-Existence[A,B] = mutual exclusion: A and B cannot both occur.

        Implemented directly rather than composing NotRespondedExistence sub-calls,
        because the sub-checker vacuity handling does not match composite semantics.
        """
        activation_rules_a = self.declare_parser_utility.parse_data_cond(self.rules["activation"])
        activation_rules_b = self.declare_parser_utility.parse_data_cond(self.rules["correlation"])
        time_rule = self.declare_parser_utility.parse_time_cond(self.rules["time"])

        a_occurs = False
        b_occurs = False
        ref_event = self.traces[0] if self.traces else None

        for event in self.traces:
            if not a_occurs and event[self.concept_name] == self.activities[0]:
                locl = {'A': event, 'T': ref_event, 'timedelta': timedelta, 'abs': abs, 'float': float}
                if eval(activation_rules_a, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                    a_occurs = True
            if not b_occurs and event[self.concept_name] == self.activities[1]:
                locl = {'A': event, 'T': ref_event, 'timedelta': timedelta, 'abs': abs, 'float': float}
                if eval(activation_rules_b, self._eval_globals, locl) and eval(time_rule, self._eval_globals, locl):
                    b_occurs = True
            if a_occurs and b_occurs:
                break

        num_activations = (1 if a_occurs else 0) + (1 if b_occurs else 0)
        vacuous_satisfaction = self.rules["vacuous_satisfaction"]
        state = None

        if not vacuous_satisfaction and num_activations == 0:
            state = TraceState.VIOLATED if self.completed else TraceState.POSSIBLY_VIOLATED
        elif a_occurs and b_occurs:
            state = TraceState.VIOLATED
        elif not self.completed:
            state = TraceState.POSSIBLY_SATISFIED
        else:
            state = TraceState.SATISFIED

        return CheckerResult(None, None, None, num_activations, self._require_state(state))

    def mpNotChainSuccession(self):
        """Not Chain Succession[A,B] = Not Chain Response[A,B]."""
        orig_corr = self.rules["correlation"]
        self.rules["correlation"] = ""
        result = self.mpNotChainResponse()
        self.rules["correlation"] = orig_corr
        return result


class CheckerResult:
    def __init__(self, num_fulfillments: Optional[int], num_violations: Optional[int], num_pendings: Optional[int],
                 num_activations: Optional[int], state: TraceState):
        self.num_fulfillments = num_fulfillments
        self.num_violations = num_violations
        self.num_pendings = num_pendings
        self.num_activations = num_activations
        self.state = state
