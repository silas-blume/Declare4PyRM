from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path
from types import ModuleType
from typing import Callable, Dict, Optional

DataPredicate = Callable[..., bool]


def _validate_predicate(name: str, predicate: DataPredicate) -> None:
    if not name.isidentifier() or name.startswith("_"):
        raise RuntimeError(
            f"Invalid predicate name '{name}'. Predicates must be public Python identifiers."
        )

    if not callable(predicate):
        raise RuntimeError(f"Predicate '{name}' must be callable.")

    sig = inspect.signature(predicate)
    required_positional = 0
    has_var_positional = False

    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_POSITIONAL:
            has_var_positional = True
            continue

        if param.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD):
            if param.default is inspect._empty:
                required_positional += 1
            continue

        if param.kind == inspect.Parameter.KEYWORD_ONLY and param.default is inspect._empty:
            raise RuntimeError(
                f"Predicate '{name}' has a required keyword-only parameter, which is not supported."
            )

    if has_var_positional:
        return

    if required_positional not in (1, 2):
        raise RuntimeError(
            f"Predicate '{name}' must accept one or two positional arguments (found {required_positional})."
        )


def _extract_predicates(module: ModuleType) -> Dict[str, DataPredicate]:
    predicates: Dict[str, DataPredicate] = {}

    for name, value in vars(module).items():
        if name.startswith("_"):
            continue
        if inspect.isfunction(value) and value.__module__ == module.__name__:
            _validate_predicate(name, value)
            predicates[name] = value

    if not predicates:
        raise RuntimeError(
            "No public predicate functions found in predicate file. "
            "Define one or more top-level functions that return bool."
        )

    return predicates


def load_predicates_from_file(predicate_file_path: Optional[str]) -> Dict[str, DataPredicate]:
    if predicate_file_path is None:
        return {}

    path = Path(predicate_file_path).expanduser()
    if not path.exists() or not path.is_file():
        raise RuntimeError(f"Predicate file not found: {path}")

    module_name = f"declare4py_user_predicates_{abs(hash(path.resolve()))}"
    spec = importlib.util.spec_from_file_location(module_name, str(path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to import predicate file: {path}")

    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        raise RuntimeError(f"Failed to execute predicate file '{path}': {exc}") from exc

    return _extract_predicates(module)


def resolve_predicates(
    predicate_file_path: Optional[str] = None,
    predicate_functions: Optional[Dict[str, DataPredicate]] = None,
) -> Dict[str, DataPredicate]:
    resolved: Dict[str, DataPredicate] = {}

    if predicate_functions:
        for name, predicate in predicate_functions.items():
            _validate_predicate(name, predicate)
            resolved[name] = predicate

    file_predicates = load_predicates_from_file(predicate_file_path)
    for name, predicate in file_predicates.items():
        if name in resolved and resolved[name] is not predicate:
            raise RuntimeError(
                f"Duplicate predicate '{name}' provided in both predicate_functions and predicate file."
            )
        resolved[name] = predicate

    return resolved
