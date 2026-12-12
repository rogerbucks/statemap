# The four layers

> **In short**
> 1. statemap looks at your code from four heights: the whole system, the business things in it, the
>    functions, and who is allowed to do what.
> 2. Each height gets its own set of step-by-step pictures, and links join them, so a problem can be traced
>    from a big idea down to the line of code.
> 3. Pick the height by the question: what talks to what, what happens to an order, what a function does,
>    or who may do it.
>
> Terms are explained once in the [glossary](glossary.md).

```mermaid
flowchart TB
  classDef arch fill:#DCE8FA,stroke:#0B57D0,color:#000
  classDef flow fill:#D6F0DC,stroke:#1E6B34,color:#000
  classDef code fill:#E9DDF7,stroke:#6B3FA0,color:#000
  classDef sec fill:#F8D7D7,stroke:#A32D2D,color:#000
  A["The whole<br/>system<br/>what talks<br/>to what<br/>(architecture)"]:::arch -->|"is made of"| W["Business<br/>things<br/>an order,<br/>a sign-up<br/>(workflow)"]:::flow
  W -->|"is carried<br/>out by"| C["Functions<br/>and jobs<br/>what the code<br/>really does<br/>(code)"]:::code
  S["Who may<br/>do what<br/>logins,<br/>trust, risky<br/>input<br/>(security)"]:::sec -.->|"protects"| C
  S -.->|"protects"| W
  subgraph Key["Key"]
    ka["Blue:<br/>the whole<br/>system"]:::arch
    kw["Green:<br/>business<br/>things"]:::flow
    kc["Purple:<br/>functions"]:::code
    ks["Red:<br/>security,<br/>drawn over<br/>the others"]:::sec
    kl["Solid arrow:<br/>is made of<br/>or carried<br/>out by.<br/>Dotted arrow:<br/>protects"]
  end
```

In words: the whole system is made of business things; business things are carried out by functions; the
security view sits over both and protects them.

## Exact rules

```
architecture   components and their lifecycles; the system graph (built for you)
     │ refines
workflow       business entities and processes: Order, Invoice, Signup
     │ implements
code           functions, handlers, jobs: the moves the code actually makes
     ┆ guards (overlay)
security       sessions, privileges, trust zones, untrusted data, sinks
```

## Solution architecture

- **What it holds:** deployable units and how they talk. One generated machine,
  `architecture:system`, has a state per component plus `outside`, and a transition per
  entry point and per event that crosses components. Extractors may add component
  lifecycle machines (boot, ready, degraded, stopped) where the code manages them.
- **What it catches:** components nothing triggers, events crossing components with no
  consumer, lifecycles with no failure or shutdown state.

## Workflow

- **What it holds:** the lifecycle of each business entity or process, from both its
  **declaration** (an enum, status column, transition table, state-machine config) and
  its **observations** (code that changes the status).
- **What it catches:** states nobody reaches, states nobody leaves, declared moves no code
  makes, code moves no declaration allows, two handlers that move the same entity to
  different places on the same event.

## Code structure

- **What it holds:** the meaningful states of functions, handlers and jobs: received,
  validated, saved, failed, waiting. Failure paths, retries, shared writes and concurrency.
- **What it catches:** failures nothing handles, retries that repeat side effects, loops
  with no exit, waits with no timeout, unlocked writes to shared resources.

## Security (an overlay)

- **What it holds:** sessions and privilege (anonymous, user, admin), trust zones, the
  checks each transition makes (`auth`), where untrusted data enters (`untrusted_input`),
  where it is cleaned (`sanitises`) and where it is used dangerously (`sink`). Security
  facts mostly sit on transitions of the other layers; the security pass adds them with
  annotations, and adds session or privilege machines of its own.
- **What it catches:** routes into protected states with no auth check on the way, moves
  that raise privilege without checking enough, boundaries crossed without a guard,
  untrusted data reaching a sink with no sanitiser on the path, secrets written in code.

## Exposure (an overlay)

- **What it holds:** what the repo's deployment files publish: a route a proxy forwards, a port a
  container publishes, a listener that binds an address. Each is a fact copied as written, with the
  environment it belongs to, how fully it could be read, and the config lines that show it.
- **Why it is not a fifth layer:** the four layers stay four. Exposure facts sit beside the code
  model and are joined to its entry moves (the ones with `entry: true`), so the report can say which
  handler a published route reaches and what checks it on the way.
- **What it catches:** a privileged route published with no check anywhere, a database published to
  everyone, debug left on in a production file, an operations endpoint that gives data away, a check
  at the edge that another way in skips. The checks are listed in [checks.md](checks.md) under
  *Deployment*, and the reading rules are in [deploy-guide.md](deploy-guide.md).
- **What it never does:** run `helm`, `terraform`, `docker compose config` or `kubectl`, or touch a
  network. Files are read, never rendered or run, so a templated value is recorded as unrendered.

## How the layers are linked

- **refines**: a state of a higher machine is expanded by a lower machine
  (`Order@paid` refines to `charge_job`).
- **implements**: a code transition carries out a workflow transition.
- **guards**: a security check protects a transition or state.
- **Shared ids**: a workflow machine is one id across every file that touches it; its
  declared and observed transitions merge by transition id. A move observed with no
  matching declared id is a cross-layer disagreement.
- **Events**: an `emits` in one machine joins a transition with the same channel and event
  in another. This is how data and control flow is followed across files and components.

## Choosing the layer when it is unclear

- It has a business name and a status a person would recognise: **workflow**.
- It is about who may do what or where data came from: **security**.
- It is a process or service starting, serving and stopping: **architecture**.
- Anything else with branches, waits or failure paths: **code**.
