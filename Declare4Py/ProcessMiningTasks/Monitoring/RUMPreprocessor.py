from __future__ import annotations

from copy import deepcopy
from typing import Dict, List, Tuple

from Declare4Py.ProcessModels.DeclareModel import DeclareModel, DeclareModelTemplate


class RUMModelPreprocessor:
    """Applies RuM-compatible model rewrites for runtime monitoring."""

    TEMPLATE_TRANSLATIONS = {
        DeclareModelTemplate.NOT_SUCCESSION.templ_str: DeclareModelTemplate.NOT_RESPONSE,
        DeclareModelTemplate.NOT_CHAIN_SUCCESSION.templ_str: DeclareModelTemplate.NOT_CHAIN_RESPONSE,
        DeclareModelTemplate.NOT_CO_EXISTENCE.templ_str: DeclareModelTemplate.NOT_RESPONDED_EXISTENCE,
    }

    def preprocess_model(self, model: DeclareModel) -> Tuple[DeclareModel, Dict[str, str]]:
        processed_model = deepcopy(model)
        processed_model.constraints = []
        processed_model.serialized_constraints = []

        restore_map: Dict[str, str] = {}
        for idx, constraint in enumerate(model.constraints):
            processed = self.preprocess_constraint(constraint)
            processed_str = self.serialize_constraint(processed)
            original_str = (
                model.serialized_constraints[idx]
                if idx < len(model.serialized_constraints)
                else self.serialize_constraint(constraint)
            )

            processed_model.constraints.append(processed)
            processed_model.serialized_constraints.append(processed_str)
            restore_map[processed_str] = original_str

        return processed_model, restore_map

    def preprocess_constraint(self, constraint: dict) -> dict:
        template: DeclareModelTemplate = constraint["template"]
        activities: List[str] = list(constraint["activities"])
        conditions: List[str] = [cond.replace("T.", "B.") for cond in constraint["condition"]]

        if template.reverseActivationTarget and len(activities) == 2:
            activities = [activities[1], activities[0]]

        template = self.TEMPLATE_TRANSLATIONS.get(template.templ_str, template)

        normalized = {
            "template": template,
            "activities": activities,
            "condition": conditions,
        }

        if template.supports_cardinality:
            normalized["n"] = int(constraint.get("n", 1))

        return normalized

    @staticmethod
    def serialize_constraint(constraint: dict) -> str:
        template = constraint["template"]
        constraint_str = template.templ_str

        if template.supports_cardinality:
            n_val = int(constraint.get("n", 1))
            if n_val > 1 or template.templ_str == "Exactly":
                constraint_str += str(n_val)

        constraint_str += "[" + ", ".join(constraint["activities"]) + "]"

        conds = constraint.get("condition", [])
        if conds:
            constraint_str += " |" + " |".join(conds)

        return constraint_str
