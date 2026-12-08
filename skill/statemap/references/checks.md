# Checks catalogue

`statemap analyse` runs these over the stitched model. Each produces **candidate**
findings; a verifier then confirms or rejects each one against the code. The verifier
section of each check says what to look at and the false positives to expect.

Severity: critical > high > medium > low > info. Finding ids (`F-` + 10 hex) come from
the check and its subject, so the same defect keeps its id, and its verdict, across runs.

## Missing states

**`no-initial-state`** (medium): a machine with states but none marked initial.
- Verify: find where the entity or function starts. Usually an extraction gap, not a code
  bug: reject with that reason, and the next extraction should fix it.

**`unreachable-state`** (medium): no path from the initial states reaches this state.
- Verify: search the whole repo for the state's name or enum value being assigned. Code in
  migrations, admin tools, scripts or SQL may set it; if so, reject and say where.
- Real when: an enum value nothing sets, a status left from an old feature.

**`dead-end-state`** (medium): a state that is not terminal or error and has no way out.
Not reported for unreachable states.
- Verify: look for any code that moves the entity out of this state. A manual process or
  a support tool counts, but say so; it is still worth recording.

**`wait-without-timeout`** (low): a waiting state with no timeout, expiry or cancel exit.
- Verify: check for a timeout in the call itself (HTTP client, queue visibility timeout,
  lease). If one exists, reject.

**`no-failure-state`** (medium): a saga, job, workflow, entity or component machine whose
transitions can fail but that has no error state and no `failure_to`.
- Verify: check whether failure is recorded elsewhere (a separate failed-jobs table, dead
  letter queue). If it is, reject and name it.

## Missing links

**`undeclared-state-ref`** (medium): a transition names a state that no file declares.
- Usually two files disagree on a state's name. Verify the real value.

**`orphan-emit`** (low): an event is emitted and nothing in the model consumes it. Not
raised for `call` events: a call into a helper with no states of its own is normal.
- Verify: search for consumers in unreviewed code, other repos, infrastructure config.
  Events meant to leave the system should use channel `external`.

**`orphan-consume`** (medium; low for http and call): something waits for an event nobody
emits and it is not an entry point. Calls are often made by name, through a dispatch table,
or from code outside the review, so a `call` with no caller is only a hint.
- Verify: find the producer. If it is another system, the consumer should be `entry: true`.
  If no producer exists, the handler is dead code or the producer was lost.

**`unresolved-ref`** (info, low for routes and events): a referenced symbol, route or event
was not found in the repo's symbol index.
- Often a library call. Only matters when the target was expected to be in this repo.

**`broken-link`** (medium): a link or annotation points at a machine, state or transition
that does not exist.
- An extraction error almost always. Fix the fragment.

**`declared-not-implemented`** (medium): a declared transition that no observed code makes,
in a machine where other declared transitions are observed.
- Verify: search for the move (assignment, method call, library event). Real when: a step
  in the documented process that the code skips or never finished.

**`orphan-component`** (low): a component with no entry point and nothing sending to it.
- Verify: look for how it is started (scheduler config, Procfile, k8s CronJob, import side
  effects). Real when: dead code, or a trigger that exists only in someone's head.

## Paradoxes

**`nondeterministic-transition`** (high when the guards are recorded and overlap; low when a
guard is missing on either side, since that is usually a dropped if/else; not raised when
both moves are inferred and the overlap is not certain): the same state and event lead to
two different states.
- Verify: are both handlers live for the same event? Is there an ordering that makes them
  exclusive (if/elif, priority, first-match router)? If the code makes them exclusive,
  reject and say how; the guard was extracted wrongly.
- Real when: two listeners or rules fire on one event and both move the entity.

**`unsatisfiable-guard`** (medium): a guard that can never be true.
- Verify the guard against the code; extraction may have dropped an OR.

**`terminal-with-exit`** (medium): a state marked terminal has an outgoing transition.
- Either the state is not really terminal (fix the declaration) or the code reopens
  something that should stay closed (a real bug: refunded orders being shipped).

**`cannot-finish`** (high): states inside a loop from which no terminal or error state can
be reached, in a machine that is not long-lived.
- Verify: is there a break, return, exception or max-attempts the extraction missed? If
  the machine is meant to run forever, mark it `long_lived` and reject.

**`undeclared-transition`** (high): code moves an entity in a way its declaration does not
allow. The layers disagree.
- Verify: confirm the assignment happens and is reachable. Real when: shortcuts, admin
  tools, bulk jobs, or two code paths written by different people.

**`state-kind-conflict`**, **`machine-conflict`** (medium): files describe the same state or
machine differently (terminal in one, normal in another; workflow in one, code in another).
- Decide which is right from the code and fix the losing fragment.

## Error handling

**`unhandled-failure`** (medium): a transition that can fail with no `failure_to`, no
`propagates`, and no failure exit from the state it starts in. Not raised inside a plain
`function` machine unless the transition is an entry point: a function that raises leaves
the failure to its caller, which is checked in its own right.
- Verify: follow the exception. Is it caught higher up (middleware, a job runner that
  retries and dead-letters)? If so, reject and say where; if it surfaces as a 500 or a
  silently stuck entity, confirm.

**`retry-not-idempotent`** (high when known not idempotent; low when unknown): a retried
action that is not safe to repeat.
- Verify: look for an idempotency key, upsert, unique constraint or check-then-act.

**`unguarded-shared-write`** (medium): a shared resource written by several machines, or by
a concurrent handler, without a lock.
- Verify: transactions, row locks, optimistic version columns, single-writer queues.

## Security

**`privilege-escalation`** (critical): a transition into a higher privilege whose checks do
not cover that privilege (none, or only a lower role).
- Verify: read the decorator or middleware chain on the route. Real when: role set from
  request data, impersonation without an admin check.

**`unguarded-boundary`** (high when marked crossing; medium when trust zones differ): control
crosses a trust boundary with no auth on that transition. Not raised for an operator's own
command line (`cli`) unless the transition is marked as crossing.
- Verify: is the check made on an earlier transition, or by infrastructure (mTLS, network
  policy)? If so, reject and name it.

**`auth-bypass-path`** (critical): from an entry point with no auth, a path of transitions
with no auth reaches a state that requires a privilege.
- Verify: the whole route stack, including app-wide middleware and router-level guards.

**`taint-to-sink`** (critical for sql, shell, eval, deserialise; high otherwise): untrusted
input reaches a sink with no sanitiser on the path.
- Verify: trace the actual value. Parameterised queries, ORMs, `shell=False` with a list,
  auto-escaping templates and strict type parsing all count as sanitising.

**`secret-in-code`** (high): a secret was seen in the code (location only).
- Verify it is a real credential and not a test placeholder. Treat real ones as
  compromised: rotate, do not only move.

## Mission

Raised only when an accepted mission and expectations exist (`statemap mission`). A
capability is checked over the same path graph as the security checks: from every entry
point (or the starts the expectation names), carrying the highest privilege proven so far.

**`mission-capability`** (missing: high for must, medium for should, low for could;
partly there: one step lower): a capability no path reaches, that the binder found absent,
that is reachable with less privilege than it should need, or whose evidence of done has
no test in the repo.
- Verify: search the code for the capability under other names, routes or jobs the model
  may not hold. Reject when it exists (and say where, so it can be bound). For partial:
  confirm the missing privilege check or the missing test.

**`mission-invariant`** (the invariant's severity, high by default): a move into a
forbidden state from a state the invariant does not allow, or without the privilege it
requires. Counted even when no entry point reaches the move: it is in the code.
- Verify: is the move live (called anywhere, or reachable by an admin tool or migration)?
  Dead code still breaks the invariant; say so and keep it at a lower severity.

The mission also changes other findings: a non-goal's machines report incompleteness as
`info`, and orphan-event findings for events an external system in the context produces
or consumes are dropped.

## Adding a check

1. Write a function in `scripts/smlib/checks.py` decorated with `@check("id", "category")`
   that yields `finding(...)`.
2. Add it here with what it means, how to verify it and its false positives.
3. Plant a defect for it in `evals/fixtures/shop` and add it to `expected.json`, plus a
   negative control.
