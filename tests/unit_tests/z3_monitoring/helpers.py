"""Shared test helpers for Z3 runtime monitoring tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from pm4py.objects.log.obj import Event, EventLog, Trace

from Declare4Py.D4PyEventLog import D4PyEventLog
from Declare4Py.ProcessMiningTasks.Monitoring.Z3RuntimeBackend import Z3RuntimeBackend
from Declare4Py.ProcessModels.DeclareModel import DeclareModel

_TS_BASE = datetime(2024, 1, 1, tzinfo=timezone.utc)


def build_model(model_text: str) -> DeclareModel:
    model = DeclareModel()
    model.parse_from_string(model_text)
    return model


def build_d4py_log(traces: list[list[str]]) -> D4PyEventLog:
    log = EventLog()
    log._properties["pm4py:param:timestamp_key"] = "time:timestamp"
    log._properties["pm4py:param:activity_key"] = "concept:name"

    for trace_idx, event_names in enumerate(traces):
        trace = Trace()
        trace.attributes["case:concept:name"] = f"case_{trace_idx}"
        trace.attributes["concept:name"] = f"case_{trace_idx}"

        for event_idx, event_name in enumerate(event_names):
            event = Event()
            event["concept:name"] = event_name
            event["time:timestamp"] = _TS_BASE + timedelta(seconds=event_idx)
            trace.append(event)

        log.append(trace)

    return D4PyEventLog(log=log)


def build_d4py_log_from_events(traces: list[list[dict]]) -> D4PyEventLog:
    log = EventLog()
    log._properties["pm4py:param:timestamp_key"] = "time:timestamp"
    log._properties["pm4py:param:activity_key"] = "concept:name"

    for trace_idx, event_dicts in enumerate(traces):
        trace = Trace()
        trace.attributes["case:concept:name"] = f"case_{trace_idx}"
        trace.attributes["concept:name"] = f"case_{trace_idx}"

        for event_idx, event_values in enumerate(event_dicts):
            event = Event()
            for key, value in event_values.items():
                event[key] = value
            if "time:timestamp" not in event:
                event["time:timestamp"] = _TS_BASE + timedelta(seconds=event_idx)
            trace.append(event)

        log.append(trace)

    return D4PyEventLog(log=log)


def make_event(name: str, offset_seconds: int = 0, **attrs) -> dict:
    """Convenience factory for a minimal event dict."""
    ev: dict = {
        "concept:name": name,
        "time:timestamp": _TS_BASE + timedelta(seconds=offset_seconds),
    }
    ev.update(attrs)
    return ev


def z3_evaluate(model: DeclareModel, trace_names: list[str], completed: bool = True):
    """Evaluate a trace against a model using the Z3 backend directly."""
    backend = Z3RuntimeBackend(consider_vacuity=False)
    trace = [make_event(n, i) for i, n in enumerate(trace_names)]
    return backend.evaluate_trace(trace, model, "concept:name", completed)
