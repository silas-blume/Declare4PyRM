# Runtime Monitoring Architecture

This document explains how the Declare4Py runtime monitoring system works — from a Declare model and an event trace to per-event constraint states and conflict detection.

---

## High-Level Overview

The system evaluates **Declare constraints** against **event traces** in real time. It supports two modes (replay and streaming) and two evaluation backends (Python and Z3). After evaluation, an optional Z3-based conflict detector identifies contradictory obligations between constraints.

```mermaid
graph LR
    M["Declare Model<br/>(constraints)"] --> MON["MPDeclareRuntimeMonitor"]
    T["Event Trace"] --> MON
    MON -->|"backend=python"| PY["Python Checkers<br/>(ConstraintChecker)"]
    MON -->|"backend=z3"| Z3["Z3 Backend<br/>(Z3RuntimeBackend)"]
    PY --> R["Per-event CheckerResults"]
    Z3 --> R
    R --> CD["Z3 Conflict Detector"]
    CD --> OUT["Results Browser<br/>states + conflicts per event"]
```

---

## Two Backends, Same Interface

The Python and Z3 backends are **fully independent implementations**. They share no evaluation code. Each has its own dispatch mechanism mapping template names to checker functions.

```mermaid
graph TD
    subgraph "Python Backend"
        direction TB
        P1["ConstraintChecker.check_trace_conformance()"]
        P2["TemplateConstraintChecker"]
        P3["get_template() → method name<br/>e.g. 'Response' → mpResponse()"]
        P4["mpResponse(), mpPrecedence(), ..."]
        P1 --> P2 --> P3 --> P4
    end

    subgraph "Z3 Backend"
        direction TB
        Z1["Z3RuntimeBackend.evaluate_trace()"]
        Z2["_dispatch table<br/>{template_str → _check_* method}"]
        Z3["_check_response(), _check_precedence(), ..."]
        Z1 --> Z2 --> Z3
    end

    P4 --> CR["CheckerResult"]
    Z3 --> CR
```

This is **why the 7 shortcut templates had to be implemented in both backends** — adding them to only one would leave the other unable to evaluate those constraints.

---

## Replay vs Streaming Mode

```mermaid
sequenceDiagram
    participant U as User Code
    participant M as MPDeclareRuntimeMonitor
    participant B as Backend (Python or Z3)

    note over U,B: Replay Mode
    U->>M: run(event_log)
    loop For each trace in log
        loop For each event (i) in trace
            M->>M: append event
            M->>B: evaluate(events[0..i], completed = i == last)
            B-->>M: List[CheckerResult]
            M->>M: store snapshot in timeline
        end
    end
    M-->>U: ResultsBrowser

    note over U,B: Streaming Mode
    U->>M: process_event("trace1", event_A)
    M->>B: evaluate([event_A], completed=False)
    B-->>M: List[CheckerResult]
    M-->>U: {constraint → CheckerResult}

    U->>M: process_event("trace1", event_B)
    M->>B: evaluate([event_A, event_B], completed=False)
    B-->>M: List[CheckerResult]
    M-->>U: {constraint → CheckerResult}

    U->>M: finalize_trace("trace1")
    M->>B: evaluate([event_A, event_B], completed=True)
    B-->>M: List[CheckerResult] (final states)
    M-->>U: {constraint → CheckerResult}
```

The key difference: **replay** re-evaluates the growing prefix at each event position. **Streaming** does the same, but events arrive one at a time from external code. Both produce identical results for the same trace.

---

## The Four Trace States

Every constraint evaluation produces one of four states. The distinction between "prefix" and "completed" semantics is central to runtime monitoring.

```mermaid
stateDiagram-v2
    direction LR

    state "Prefix (trace incomplete)" as prefix {
        PS: Possibly Satisfied
        PV: Possibly Violated
    }

    state "Completed (trace done)" as completed {
        S: Satisfied
        V: Violated
    }

    PS --> S: finalize,<br/>no violations
    PS --> V: finalize,<br/>has violations
    PV --> S: finalize,<br/>violations resolved
    PV --> V: finalize,<br/>violations remain

    note left of prefix
        While the trace is still
        running, future events
        could change the outcome.
    end note

    note right of completed
        Once finalized, the
        state is definitive.
    end note
```

| State | Meaning | When |
|-------|---------|------|
| **Satisfied** | Constraint fully met | Completed trace, all obligations fulfilled |
| **Violated** | Constraint broken | Completed trace, unfulfilled obligations remain |
| **Possibly Satisfied** | On track, could still fail | Prefix, no violations yet |
| **Possibly Violated** | Has issues, could still recover | Prefix, pending obligations exist |

State priority (worst to best): `Violated < Possibly Violated < Possibly Satisfied < Satisfied`

---

## How a Single Constraint Is Evaluated

### Binary Template Pattern (e.g. Response)

Most binary templates follow the same **pending-list** pattern. Here is the flow for `Response[A, B]` ("every A must eventually be followed by B"):

```mermaid
graph TD
    START["Start: pendings=[], fulfillments=0"] --> LOOP

    LOOP["Next event"] --> IS_A{"Event matches<br/>activation activity A?"}
    IS_A -->|"Yes + condition holds"| ADD["Add to pendings"]
    IS_A -->|No| IS_B

    ADD --> IS_B{"Event matches<br/>target activity B?"}

    IS_B -->|"Yes + pendings exist"| CORR{"Correlation +<br/>time condition<br/>holds?"}
    IS_B -->|No| MORE{"More events?"}

    CORR -->|Yes| FULFILL["Remove from pendings<br/>fulfillments++"]
    CORR -->|No| MORE

    FULFILL --> MORE
    MORE -->|Yes| LOOP
    MORE -->|No| FINAL["Determine state"]

    FINAL --> C1{"completed?"}
    C1 -->|"Yes, pendings=0"| SAT["SATISFIED"]
    C1 -->|"Yes, pendings>0"| VIOL["VIOLATED"]
    C1 -->|"No, pendings=0"| PSAT["POSSIBLY_SATISFIED"]
    C1 -->|"No, pendings>0"| PVIOL["POSSIBLY_VIOLATED"]
```

### Concrete Example

Trace: `[A, C, B, A]` — Template: `Response[A, B]`

```mermaid
graph LR
    subgraph "Event 1: A"
        E1["pendings=[A₁]<br/>fulfillments=0"]
    end
    subgraph "Event 2: C"
        E2["pendings=[A₁]<br/>(no match)"]
    end
    subgraph "Event 3: B"
        E3["pendings=[]<br/>fulfillments=1<br/>(B fulfills A₁)"]
    end
    subgraph "Event 4: A"
        E4["pendings=[A₂]<br/>fulfillments=1"]
    end
    E1 --> E2 --> E3 --> E4

    E4 -->|"completed=True"| V["VIOLATED<br/>(A₂ unfulfilled)"]
    E4 -->|"completed=False"| PV["POSSIBLY_VIOLATED<br/>(B could still come)"]
```

---

## Vacuity Semantics

A constraint with **zero activations** (e.g. `Response[A, B]` but A never occurs) is ambiguous. The `consider_vacuity` flag controls interpretation:

```mermaid
graph TD
    A["num_activations == 0"] --> V{"consider_vacuity?"}
    V -->|True| SAT["SATISFIED<br/>(vacuously true)"]
    V -->|False| CHECK{"completed?"}
    CHECK -->|Yes| VIOL["VIOLATED<br/>(no evidence)"]
    CHECK -->|No| PV["POSSIBLY_VIOLATED"]
```

---

## Composite (Shortcut) Templates

Seven Declare templates are defined as logical conjunctions of primitive templates. Rather than implementing new evaluation logic, they **reuse existing checkers** and combine their results.

### Decomposition Table

```mermaid
graph TD
    subgraph "Positive Shortcuts"
        S["Succession[A,B]"] -->|AND| S1["Response[A,B]"]
        S -->|AND| S2["Precedence[A,B]"]

        CE["Co-Existence[A,B]"] -->|AND| CE1["Responded Existence[A,B]"]
        CE -->|AND| CE2["Responded Existence[B,A]"]

        AS["Alternate Succession[A,B]"] -->|AND| AS1["Alternate Response[A,B]"]
        AS -->|AND| AS2["Alternate Precedence[A,B]"]

        CS["Chain Succession[A,B]"] -->|AND| CS1["Chain Response[A,B]"]
        CS -->|AND| CS2["Chain Precedence[A,B]"]
    end

    subgraph "Negative Shortcuts"
        NS["Not Succession[A,B]"] -->|"delegates to"| NS1["Not Response[A,B]"]
        NCS["Not Chain Succession[A,B]"] -->|"delegates to"| NCS1["Not Chain Response[A,B]"]
        NCE["Not Co-Existence[A,B]"] -->|"direct impl"| NCE1["A and B cannot<br/>both occur"]
    end
```

### AND Combination Logic

When two sub-constraints are evaluated, their states are combined by taking the **worse** (lower-priority) state:

```mermaid
graph LR
    subgraph "_combine_states_and(s1, s2)"
        direction TB
        P["Priority order:<br/>VIOLATED (0)<br/>POSSIBLY_VIOLATED (1)<br/>POSSIBLY_SATISFIED (2)<br/>SATISFIED (3)"]
        R["Return: min(s1, s2)<br/>i.e. the worse state"]
    end

    EX1["Response → SATISFIED<br/>Precedence → VIOLATED"] --> C1["Succession → VIOLATED"]
    EX2["Response → POSSIBLY_SATISFIED<br/>Precedence → SATISFIED"] --> C2["Succession → POSSIBLY_SATISFIED"]
    EX3["Response → SATISFIED<br/>Precedence → SATISFIED"] --> C3["Succession → SATISFIED"]
```

### Rule Swapping for Composition

Shortcut templates store data conditions differently from primitive templates. The constraint `Succession[A, B] | condA | condB |` stores `condA` as activation and `condB` as correlation. But when decomposing:

- **Response[A,B]** needs: activation=condA, correlation="" (no inter-event correlation)
- **Precedence[A,B]** needs: activation=condB (B is now the activator), correlation=""

```mermaid
sequenceDiagram
    participant SC as _check_succession
    participant R as _check_response
    participant P as _check_precedence

    note over SC: Original rules:<br/>activation=condA, correlation=condB

    SC->>SC: Save originals
    SC->>SC: Set correlation="" (no correlation for sub-calls)

    SC->>R: _check_response(activation=condA, correlation="")
    R-->>SC: r_resp

    SC->>SC: Set activation=condB (B's condition)
    SC->>SC: Swap activities [A,B] → [A,B] (Precedence uses same order)

    SC->>P: _check_precedence(activation=condB, correlation="")
    P-->>SC: r_prec

    SC->>SC: Restore original rules
    SC->>SC: state = _combine_states_and(r_resp.state, r_prec.state)
    SC-->>SC: CheckerResult(state, total_activations)
```

### Why Not Co-Existence Is Special

Most negative shortcuts simply delegate to a single primitive (e.g. `Not Succession` → `Not Response`). But `Not Co-Existence` cannot be composed from `Not Responded Existence` because of a **vacuity edge case**:

```mermaid
graph TD
    subgraph "Attempted Composition (BROKEN)"
        NRE1["Not RE[A,B]: If A occurs,<br/>B must NOT occur"]
        NRE2["Not RE[B,A]: If B occurs,<br/>A must NOT occur"]
        COMP["AND these two"]
    end

    subgraph "Problem: trace = [A] only"
        T["A occurs, B does not"]
        NRE1_OK["Not RE[A,B] → SATISFIED<br/>(A occurred, B didn't)"]
        NRE2_FAIL["Not RE[B,A] → ???<br/>B never activated"]
        VAC{"vacuity=False"}
        VAC -->|"0 activations"| VIOL["VIOLATED"]
    end

    COMP --> T
    T --> NRE1_OK
    T --> NRE2_FAIL
    NRE2_FAIL --> VAC

    subgraph "Correct semantics"
        DIRECT["Not Co-Existence: A and B<br/>must not BOTH occur"]
        ONLY_A["Only A occurs → SATISFIED ✓"]
    end
```

The fix: implement `Not Co-Existence` directly — check whether both A and B appear, and only report VIOLATED if they both do.

---

## Conflict Detection

After evaluating all constraints for a trace position, the Z3 backend checks whether any **pair of constraints creates an unsatisfiable obligation**.

### Obligation Families

Each template maps to an **obligation family** with a polarity:

| Template | Family | Polarity |
|----------|--------|----------|
| Response | `response` | positive |
| Not Response | `response` | negative |
| Succession | `response` | positive |
| Not Succession | `response` | negative |
| Responded Existence | `responded_existence` | positive |
| Not Responded Existence | `responded_existence` | negative |
| Co-Existence | `responded_existence` | positive |
| Not Co-Existence | `responded_existence` | negative |
| Chain Response | `chain_response` | positive |
| Not Chain Response | `chain_response` | negative |
| Chain Succession | `chain_response` | positive |
| Not Chain Succession | `chain_response` | negative |
| Precedence | `precedence` | positive |
| Not Precedence | `precedence` | negative |

### Detection Flow

```mermaid
graph TD
    R["CheckerResults<br/>(per constraint)"] -->|"filter: num_activations > 0"| OBL["Build obligations<br/>(family, activities, polarity)"]

    OBL --> GROUP["Group by atom_key<br/>= (family, activities_tuple)"]

    GROUP --> Z3S["Z3 Solver"]

    Z3S -->|"For each obligation"| ASSERT["assert_and_track(<br/>atom if positive,<br/>NOT atom if negative)"]

    ASSERT --> CHECK{"solver.check()"}

    CHECK -->|SAT| NONE["No conflicts"]
    CHECK -->|UNSAT| CORE["Extract unsat_core"]

    CORE --> MAP["Map core labels<br/>back to constraint indices"]

    MAP --> MARK["Mark conflicting<br/>constraints"]
```

### Conflict Example

```mermaid
graph LR
    subgraph "Model"
        C1["Response[A, B]<br/>'A must be followed by B'"]
        C2["Not Response[A, B]<br/>'A must NOT be followed by B'"]
    end

    subgraph "After event A"
        O1["Obligation: response(A,B) = TRUE"]
        O2["Obligation: response(A,B) = FALSE"]
    end

    C1 --> O1
    C2 --> O2

    O1 --> Z3["Z3: x ∧ ¬x → UNSAT"]
    O2 --> Z3

    Z3 --> CONFLICT["Both constraints<br/>flagged as conflicting"]
```

Conflicts are only raised when at least one event has **activated** both conflicting constraints. If A never occurs, Response[A,B] and Not Response[A,B] coexist without conflict.

---

## Template Taxonomy

All 26 templates organized by type:

```mermaid
graph TD
    subgraph "Unary (5)"
        U1["Existence(n)"]
        U2["Absence(n)"]
        U3["Exactly(n)"]
        U4["Init"]
        U5["End"]
    end

    subgraph "Binary Positive — Primitive (8)"
        BP1["Choice"]
        BP2["Exclusive Choice"]
        BP3["Responded Existence"]
        BP4["Response"]
        BP5["Alternate Response"]
        BP6["Chain Response"]
        BP7["Precedence"]
        BP8["Alternate Precedence"]
        BP9["Chain Precedence"]
    end

    subgraph "Binary Negative — Primitive (5)"
        BN1["Not Responded Existence"]
        BN2["Not Response"]
        BN3["Not Precedence"]
        BN4["Not Chain Response"]
        BN5["Not Chain Precedence"]
    end

    subgraph "Shortcut / Composite (7)"
        S1["Succession = Response ∧ Precedence"]
        S2["Co-Existence = RE(A,B) ∧ RE(B,A)"]
        S3["Alt. Succession = Alt.Resp ∧ Alt.Prec"]
        S4["Chain Succession = ChainResp ∧ ChainPrec"]
        S5["Not Succession → Not Response"]
        S6["Not Co-Existence (direct)"]
        S7["Not Chain Succ. → Not Chain Response"]
    end
```

---

## End-to-End Example

Trace `[A, B]` evaluated against `Succession[A, B]`:

```mermaid
sequenceDiagram
    participant User
    participant Mon as MPDeclareRuntimeMonitor
    participant Z3B as Z3RuntimeBackend
    participant Resp as _check_response
    participant Prec as _check_precedence
    participant Comb as _combine_states_and
    participant CD as Conflict Detector

    User->>Mon: process_event("t", A)
    Mon->>Z3B: evaluate_trace([A], completed=False)
    Z3B->>Z3B: _check_succession dispatched

    Z3B->>Resp: _check_response([A], completed=False)
    Note over Resp: A activates, no B yet<br/>pendings=[A], state=POSSIBLY_VIOLATED
    Resp-->>Z3B: r_resp(POSSIBLY_VIOLATED)

    Z3B->>Prec: _check_precedence([A], completed=False)
    Note over Prec: No B seen, 0 activations<br/>state=POSSIBLY_VIOLATED
    Prec-->>Z3B: r_prec(POSSIBLY_VIOLATED)

    Z3B->>Comb: combine(POSSIBLY_VIOLATED, POSSIBLY_VIOLATED)
    Comb-->>Z3B: POSSIBLY_VIOLATED

    Z3B-->>Mon: [CheckerResult(POSSIBLY_VIOLATED)]
    Mon-->>User: {"Succession[A, B]...": POSSIBLY_VIOLATED}

    User->>Mon: process_event("t", B)
    Mon->>Z3B: evaluate_trace([A, B], completed=False)
    Z3B->>Resp: _check_response([A,B], completed=False)
    Note over Resp: A activated, B fulfills<br/>state=POSSIBLY_SATISFIED
    Resp-->>Z3B: r_resp(POSSIBLY_SATISFIED)
    Z3B->>Prec: _check_precedence([A,B], completed=False)
    Note over Prec: B activated, A precedes<br/>state=POSSIBLY_SATISFIED
    Prec-->>Z3B: r_prec(POSSIBLY_SATISFIED)
    Z3B->>Comb: combine(POSSIBLY_SATISFIED, POSSIBLY_SATISFIED)
    Comb-->>Z3B: POSSIBLY_SATISFIED
    Z3B-->>Mon: [CheckerResult(POSSIBLY_SATISFIED)]
    Mon-->>User: {"Succession[A, B]...": POSSIBLY_SATISFIED}

    User->>Mon: finalize_trace("t")
    Mon->>Z3B: evaluate_trace([A, B], completed=True)
    Z3B->>Resp: _check_response([A,B], completed=True)
    Resp-->>Z3B: r_resp(SATISFIED)
    Z3B->>Prec: _check_precedence([A,B], completed=True)
    Prec-->>Z3B: r_prec(SATISFIED)
    Z3B->>Comb: combine(SATISFIED, SATISFIED)
    Comb-->>Z3B: SATISFIED
    Z3B->>CD: detect conflicts
    CD-->>Z3B: no conflicts
    Z3B-->>Mon: [CheckerResult(SATISFIED)]
    Mon-->>User: {"Succession[A, B]...": SATISFIED}
```
