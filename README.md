# Declare4Py Runtime Monitoring

`declare4py-rm` extends [Declare4Py](https://github.com/ivanDonadello/Declare4Py) with runtime monitoring for MP-Declare models. It keeps Declare4Py's declarative process-mining features, including conformance checking, discovery, query checking, log generation, and encodings.

Runtime monitoring evaluates each case while it is still running. It can replay complete logs or accept events one at a time, reporting a state for every monitored constraint after each event.

## Installation

```bash
pip install declare4py-rm
```

The distribution is named `declare4py-rm`; imports continue to use `Declare4Py`. Python 3.9.7 or later is required. The Z3 backend is installed as a dependency.

For LTLf conformance checking, install the [Lydia](https://github.com/whitemech/lydia) Docker backend as described by [logaut](https://github.com/whitemech/logaut).

## Runtime Monitoring

Runtime monitoring evaluates MP-Declare constraints over a growing trace. Before a trace is finalized, a result is provisional: `POSSIBLY_SATISFIED` means the observed prefix is on track, while `POSSIBLY_VIOLATED` means a future event may still repair it. After `finalize_trace`, states are definitive: `SATISFIED` or `VIOLATED`.

```python
from datetime import datetime, timedelta, timezone

from Declare4Py.ProcessModels.DeclareModel import DeclareModel
from Declare4Py.ProcessMiningTasks.Monitoring import MPDeclareRuntimeMonitor

model = DeclareModel().parse_from_string("\n".join([
  "activity Pay",
  "activity Archive",
  "Response[Pay, Archive] | | |",
]))

monitor = MPDeclareRuntimeMonitor(model, backend="z3", consider_vacuity=False)
start = datetime(2024, 1, 1, tzinfo=timezone.utc)

after_pay = monitor.process_event("order_1", {
  "concept:name": "Pay",
  "time:timestamp": start,
})
assert after_pay["Response[Pay, Archive] | | |"].state.value == "Possibly Violated"

monitor.process_event("order_1", {
  "concept:name": "Archive",
  "time:timestamp": start + timedelta(seconds=1),
})
final = monitor.finalize_trace("order_1")
assert final["Response[Pay, Archive] | | |"].state.value == "Satisfied"
```

Use `run(D4PyEventLog)` to replay a complete event log. It returns a `RuntimeMonitoringResultsBrowser`, which exposes event-level states through `get_event_states()` and tabular metrics through `get_metric_frame()`.

The default `backend="python"` uses the standard Declare checker. `backend="z3"` independently evaluates the monitoring templates and additionally detects activated contradictory obligations. Call `get_last_conflicts(trace_id)` for Boolean flags and `get_last_conflict_explanations(trace_id)` for the corresponding unsat-core diagnostics. The Python backend intentionally returns no conflict diagnostics.

`rum_preprocessing=True` applies RuM-compatible rewrites internally while keeping original constraint strings in returned results.

## Predicates Are Not Monitoring

Predicates are ordinary Python functions used inside MP-Declare data conditions. They determine whether an event activates a constraint or whether an activation and target event satisfy a correlation condition. They do not keep case state, consume a stream, finalize traces, or produce monitoring results.

Place public, top-level functions in a Python file and pass its path through `predicate_file_path`. A predicate must accept one or two positional arguments. One argument is useful for an event attribute; two arguments are useful for values from an activation (`A`) and target (`T`) event.

```python
# predicates.py
def is_priority(value):
  return value in {"high", "urgent"}


def same_customer(activation_customer, target_customer):
  return activation_customer == target_customer
```

```python
from Declare4Py.ProcessMiningTasks.Monitoring import MPDeclareRuntimeMonitor

model = DeclareModel().parse_from_string("\n".join([
  "activity Request",
  "activity Approve",
  "Response[Request, Approve] | is_priority(A.priority) | same_customer(A.customer, T.customer) |",
]))

monitor = MPDeclareRuntimeMonitor(
  model,
  backend="z3",
  predicate_file_path="predicates.py",
)
```

Predicate files are imported and executed as trusted local Python code; they are not sandboxed. The same `predicate_file_path` option is available on `MPDeclareAnalyzer` for complete-trace conformance checking.

## Further Reading

- [Runtime monitoring architecture](docs/runtime_monitoring_architecture.md): state semantics, replay versus streaming, template composition, and Z3 conflicts.
- [Conflict explanation examples](docs/source/tutorials/runtime_monitoring_conflict_examples.rst): consuming conflict flags and unsat-core payloads.
- [Declare4Py tutorials](https://github.com/ivanDonadello/Declare4Py/tree/main/docs/source/tutorials): event logs, models, conformance checking, discovery, filtering, encodings, and log generation.

## Citing Declare4Py
If you use Declare4Py in your research, please use the following BibTeX entry.

```
@inproceedings{DonadelloRMS22,
  author    = {Ivan Donadello and
               Francesco Riva and
               Fabrizio Maria Maggi and
               Aladdin Shikhizada},
  title     = {Declare4Py: {A} Python Library for Declarative Process Mining},
  booktitle = {{BPM} (PhD/Demos)},
  series    = {{CEUR} Workshop Proceedings},
  volume    = {3216},
  pages     = {117--121},
  publisher = {CEUR-WS.org},
  year      = {2022}
}
```

