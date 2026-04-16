Runtime Monitoring Conflict Explanations
=======================================

This page shows how to consume conflict diagnostics produced by the Z3 runtime backend.

The conflict API exposes two levels:

1. boolean conflict flags per constraint;
2. explanation payloads containing unsat core details and contradicting constraints.

Streaming Example
-----------------

The snippet below demonstrates early conflict detection while events are still arriving.

.. code-block:: python

   from datetime import datetime, timezone

   from Declare4Py.ProcessModels.DeclareModel import DeclareModel
   from Declare4Py.ProcessMiningTasks.Monitoring.MPDeclareRuntimeMonitor import MPDeclareRuntimeMonitor

   model = DeclareModel().parse_from_string("\n".join([
       "activity Pay",
       "activity Archive",
       "Response[Pay, Archive] | | |",
       "Not Response[Pay, Archive] | | |",
   ]))

   monitor = MPDeclareRuntimeMonitor(model, backend="z3", consider_vacuity=False)
   monitor.process_event(
       "order_1",
       {
           "concept:name": "Pay",
           "time:timestamp": datetime(2024, 1, 1, tzinfo=timezone.utc),
       },
   )

   conflicts = monitor.get_last_conflicts("order_1")
   explanations = monitor.get_last_conflict_explanations("order_1")

   print(conflicts["Response[Pay, Archive] | | |"])
   print(explanations["Response[Pay, Archive] | | |"]["contradicting_constraints"])

Replay Example
--------------

The replay path returns event-level diagnostics through RuntimeMonitoringResultsBrowser.

.. code-block:: python

   from datetime import datetime, timedelta, timezone

   from pm4py.objects.log.obj import Event, EventLog, Trace

   from Declare4Py.D4PyEventLog import D4PyEventLog
   from Declare4Py.ProcessModels.DeclareModel import DeclareModel
   from Declare4Py.ProcessMiningTasks.Monitoring.MPDeclareRuntimeMonitor import MPDeclareRuntimeMonitor

   model = DeclareModel().parse_from_string("\n".join([
       "activity A",
       "activity B",
       "Precedence[A, B] | | |",
       "Not Precedence[A, B] | | |",
   ]))

   log = EventLog()
   log._properties["pm4py:param:timestamp_key"] = "time:timestamp"
   log._properties["pm4py:param:activity_key"] = "concept:name"

   trace = Trace()
   trace.attributes["case:concept:name"] = "case_1"
   trace.attributes["concept:name"] = "case_1"

   ev_a = Event()
   ev_a["concept:name"] = "A"
   ev_a["time:timestamp"] = datetime(2024, 1, 1, tzinfo=timezone.utc)

   ev_b = Event()
   ev_b["concept:name"] = "B"
   ev_b["time:timestamp"] = datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=1)

   trace.append(ev_a)
   trace.append(ev_b)
   log.append(trace)

   browser = MPDeclareRuntimeMonitor(model, backend="z3").run(D4PyEventLog(log=log))
   event_details = browser.get_event_conflict_explanations("case_1", 1)

   payload = event_details["Precedence[A, B] | | |"]
   print(payload["obligation_family"])
   print(payload["unsat_core_constraints"])

Payload Fields
--------------

For a conflicting constraint, explanation payloads include:

- constraint_index
- obligation_family
- activities
- polarity
- unsat_core_labels
- unsat_core_constraint_indices
- core_constraint_indices
- contradicting_constraint_indices
- unsat_core_constraints
- core_constraints
- contradicting_constraints

The list fields ending in "constraints" are human-readable strings, while fields ending in
"constraint_indices" preserve index-level references for programmatic processing.
