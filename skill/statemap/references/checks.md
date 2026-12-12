# Checks catalogue

> **In short**
> 1. A check is a rule the scripts run over the pictures to spot something that looks wrong, such as a
>    stage nothing leads to or a failure nobody handles.
> 2. Each thing it spots is only a guess until a reviewer opens the code and confirms or rules it out.
> 3. A confirmed problem is fixed, the fix is reviewed, and the next run shows whether it is gone.
>
> Terms are explained once in the [glossary](glossary.md).

```mermaid
flowchart LR
  classDef good fill:#D6F0DC,stroke:#1E6B34,color:#000
  classDef bad fill:#F8D7D7,stroke:#A32D2D,color:#000
  classDef wait fill:#FFF0C2,stroke:#8A5A00,color:#000
  classDef work fill:#DCE8FA,stroke:#0B57D0,color:#000
  P["A check<br/>spots a<br/>possible<br/>problem<br/>(candidate)"]:::work --> R{"Reviewers<br/>look at<br/>the code"}
  R -->|"agree it<br/>is real"| C["Confirmed"]:::bad
  R -->|"say it is<br/>not real"| X["Ruled out<br/>(rejected)"]:::good
  R -->|"cannot<br/>agree"| U["Unsure<br/>(uncertain)"]:::wait
  C --> F["Fix made<br/>and<br/>reviewed<br/>(fixed)"]:::work
  F --> N{"The next run"}
  N -->|"problem<br/>gone"| S["Solved<br/>(resolved)"]:::good
  N -->|"still<br/>there"| B["Back again<br/>(reopened)"]:::bad
  B --> F
  F -->|"review turns<br/>the fix down"| C
  F -->|"turned down<br/>3 times"| D["A person<br/>decides<br/>needs_decision"]:::wait
  subgraph Key["Key:<br/>colour"]
    g["Good:<br/>no problem<br/>left"]:::good
    b["A real<br/>problem"]:::bad
    w["Waiting for<br/>a person<br/>or unsure"]:::wait
    k["Work in<br/>progress"]:::work
  end
```

In words: a check spots a possible problem. Reviewers agree it is real, say it is not real or cannot agree.
A confirmed problem gets a fix, the fix is reviewed, and the next run proves it is gone or still there.
After three failed fixes, a person decides.

## Exact rules

`statemap analyse` runs these over the stitched model. Each produces **candidate**
findings; a verifier then confirms or rejects each one against the code. The verifier
section of each check says what to look at and the false positives to expect.

Severity: critical > high > medium > low > info. Finding ids (`F-` + 10 hex) come from
the check and its subject, so the same defect keeps its id, and its verdict, across runs.

## Finding lifecycle

Every finding carries one status. Defined once, in `LIFECYCLE` in `scripts/smlib/checks.py`;
the CLI, the report, the mission check and the docs all read it, and an illegal move is
refused.

| Status | Meaning | Moves to (and what moves it) |
|---|---|---|
| `candidate` | a check found it; nobody has judged it | `confirmed`, `rejected` or `uncertain` (a verdict). If the check stops finding it, it is removed from the list |
| `confirmed` | a verifier agrees it is real. With a partial fix recorded and waiting for review it stays `confirmed` (`fix.review` is `pending`); a fix recorded as `needs_decision` moves it to `needs_decision` | `fixed` (a fix record), `needs_decision` (the fix cap, or a fixer record), `uncertain` or `rejected` (a later verdict), `resolved` (the code no longer has it), `candidate` (the code it rests on changed) |
| `uncertain` | verifiers disagree, or could not settle it | `confirmed`, `rejected`, `candidate` (the code changed). If it disappears it is removed from the list and never marked fixed or gone: nobody confirmed it |
| `rejected` | a verifier says it is a false positive | `confirmed`, `uncertain` (a later verdict), `candidate` (the code changed). If it disappears it is removed |
| `fixed` | a fix record was applied and waits for a re-run, and for its fix review while `fix.review` is `pending` | `resolved` (a re-run shows it gone), `reopened` (a re-run shows it still there), `confirmed` (the review rejected the fix), `needs_decision` (the review rejected it for the third time) |
| `reopened` | a fix was applied (or it was resolved) and the finding is still there or back | `fixed`, `confirmed` (the review rejected the fix), `needs_decision`, `resolved`, `candidate` (the code changed: verify again) |
| `needs_decision` | the fix was rejected three times, or a fixer said a person must decide: no further fix is briefed | `confirmed` (`S retry <id>`, one more round), `resolved`, `candidate` (the code changed) |
| `resolved` | a confirmed or fixed finding gone from the code since the last run; stays on the list | `reopened` (it came back) |

A finding with no status is `candidate`. Verdicts are not applied to `fixed`, `reopened`,
`needs_decision` or `resolved` findings: the fix loop owns them. Only `confirmed` and
`reopened` findings are briefed for fixing; a fix review applies only to `fixed`,
`confirmed` and `reopened` findings with a fix waiting. Any other move is refused with a
message saying where the finding is and where it may go. The code is the source of this
table: `LIFECYCLE` in `scripts/smlib/checks.py`; gaps (`open`, `covered`, `dismissed`) have
their own small table next to it.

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
- A state the extractor marked terminal is left alone. A stored or per-run recomputed
  label with no way out should be marked terminal (extraction guide, "Statuses that are
  stored, recomputed or only labels"); reject a finding on one that was not, and note it.

**`wait-without-timeout`** (low): a waiting state with no timeout, expiry or cancel exit.
- Verify: check for a timeout in the call itself (HTTP client, queue visibility timeout,
  lease). If one exists, reject.

**`no-failure-state`** (medium): a saga, job, workflow, entity or component machine whose
transitions can fail but that has no error state and no `failure_to`. Steps marked
`propagates` (a shell script with `set -e`, say) are not counted.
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
both moves are inferred and the overlap is only likely, never when it could not be decided): the same state and event lead to
two different states. The guards are compared as condition trees (`all`, `any`, `not`, comparisons
and opaque calls; see "Guards" in the extraction guide): two moves overlap when both conditions can be
true at once, and the finding gives an example ("total = 150 and region = EU"). When the trees are too
big to expand (more than 256 branches) or use a comparison that cannot be decided here (an order test
on text, or two variables compared with each other where no example could be found), or one move has a
tree and the other only guard text, the finding says "could not be shown to be exclusive", is low severity, and goes to the
verifier: it is never read as "no overlap".
- Verify: are both handlers live for the same event? Is there an ordering that makes them
  exclusive (if/elif, priority, first-match router)? If the code makes them exclusive,
  reject and say how; the guard was extracted wrongly.
- Real when: two listeners or rules fire on one event and both move the entity.

**`uncovered-case`** (info): from one state, on one event, every move is guarded by a condition tree and
some case matches none of them (the finding gives an example). Raised only when the whole question can be
decided; not raised when the only uncovered values lie past the lowest or highest number written for a
variable (counts are usually never negative), nor when the tree is too big to decide.
- Verify: is something else handling that case (a default branch, a caller that cannot send it)? If
  nothing should happen there, reject and say so.

**`unsatisfiable-guard`** (medium): a guard that can never be true (proved from its condition tree).
- Verify the guard against the code; extraction may have dropped an OR.

**`terminal-with-exit`** (medium): a state marked terminal has an outgoing transition.
- Either the state is not really terminal (fix the declaration) or the code reopens
  something that should stay closed (a real bug: refunded orders being shipped).

**`cannot-finish`** (high): states inside a loop from which no terminal or error state can
be reached, in a machine that is not long-lived.
- Verify: is there a break, return, exception or max-attempts the extraction missed? If
  the machine is meant to run forever, mark it `long_lived` and reject.

**`error-to-success`** (high when it emits the same event as the success path; medium
otherwise): an error state moves to a terminal state that does not read as a failure, so
callers cannot tell a failure from a success.
- Verify: is the failure recorded or signalled some other way (a different return value, a
  status field, a log the caller reads), or is the move a real recovery (a fallback that
  does the work)? If so, reject and say where.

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
command line (`cli`) unless the transition is marked as crossing. When deployment files were read and every
public way in to an entry move passes a check at the edge, the message adds a note saying so (the finding
itself, its severity and its id do not change: the edge check is credited only in the `dx-` findings).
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

## Simplification

Nothing in this category is a defect: it says the code could be smaller or plainer. A
verifier **confirms** a simplification only when it is real **and** keeps behaviour: same
results for callers, users and behaviour tests. Reject when the two pieces change for
different reasons, the "dead" code is reached dynamically, or a repeated check guards a
second caller.

**`equivalent-states`** (low): two or more states of one machine with the same ways out
(at least two), to the same places, and the same kind, trust and privilege.
- Verify: does anything outside read which state it is in (a status shown to users, a
  report, an audit)? If so the states carry meaning: reject.

**`duplicate-transition`** (low): two transitions with different ids, the same start and
the same behaviour (event, guard, checks, effects).
- Verify: read both handlers; confirm when they are copies.

**`duplicate-machine`** (low): machines whose states and moves match under different
names: copied logic.
- Verify: confirm when one parameterised implementation would do for both.

**`repeated-auth-check`** (info): a named privilege check (`admin`, `manager`) that every
modelled path has already proven. Proofs of identity (`password`, `mfa`, `token`) are never
reported: a second factor or a re-confirmation before a delete is a different control.
- Verify: is the code also reachable another way (a job, another route, a library
  user)? Is it deliberate defence in depth? Either way, reject; confirm only when the
  second check can go.

**`simplify-proposal`** (medium from about 200 lines saved, low from 30, info below): a
proposal from the simplify pass (`[kind] summary`). Its id comes from where it points
(component, kind, file, line), so a re-run of the pass keeps its verdict. While a file it
read has changed or gone it stays, marked stale, until the pass runs again; if its record
cannot be read, the finding is held as it was.
- Verify: check every caller (`grep` the whole repo, including string dispatch and
  config), then that the change keeps behaviour and that each test it removes is not the
  only one covering something.

**Experience items are kept.** A state or transition that an item in the mission's
`experience` block `binds` (a signature moment, say) is never proposed for merging or
removal: `equivalent-states`, `duplicate-transition` and `duplicate-machine` leave it out,
and a `simplify-proposal` whose evidence points into it (same file, within two lines) is
held at info with `protected_by` set and kept out of fix batches. To simplify it anyway,
change the mission first.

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

A capability keeps one finding id whatever its status, so a verdict survives it moving
from missing to partial. While `mission.json` or `expectations.json` cannot be read or is
not valid, mission findings are held as they were; a capability or invariant a person
removed from the mission drops its finding (it is not counted as fixed). Privilege names
in expectations must be in `privilege_order`.

The mission also changes other findings: a non-goal's machines report incompleteness as
`info`, and orphan-event findings for events an external system in the context produces
or consumes are dropped.

## Experience

What the person using the product meets, rather than whether the code conforms. These
checks apply to machines that model a user interface: machines of kind `ui`, and any
machine with a transition on channel `ui` (which covers a workflow whose entry points are
UI actions). Much of the signal is in state and event names (`loading`, `confirm`,
`undo`, `orders_list`), so each finding is a candidate for a verifier to check against
the screens, components and copy. Names are split on case and punctuation, so
`confirmDelete` and `confirm_delete` read the same.

**`ui-async-feedback`** (medium when error feedback is missing, otherwise low): a UI
action that hands work to another part of the system (it emits an event, crosses a
boundary, or leads to a step in another machine that can fail) or can fail itself, where
the model shows:
- no **loading state** (only asked of work handed elsewhere): the action does not land in
  a `wait` state or one named loading, saving, sending, pending, processing...;
- no **error feedback** (only asked when it can fail): no `failure_to`, and nothing out
  of the state it lands in goes to an error state or on a failure event;
- no **success confirmation**: the person stays on the same screen, with no state named
  saved, sent, done, confirmed... and no notification (toast, flash, banner) emitted. A
  move to a new, non-failure screen counts as showing the result.
- Verify: open the component and look for a spinner, disabled button, optimistic update,
  error toast or inline message the model did not hold. Reject when the feedback is there
  (and say where, so extraction can model it).
- False positives: global loading bars and error boundaries outside the component; toasts
  raised by a shared helper; optimistic UI that never waits.

**`ui-no-empty-state`** (low): a state that looks like a list or collection view (list,
index, inbox, feed, results, cart, history, search...) in a `ui` machine, or one a UI step
leads to, with no empty state anywhere in the machine (a state named empty, no_results,
first_run, `no_...`) and no guard on its moves that tests for none (`length`, `count`,
`== 0`, `empty`).
- Verify: what does the view render with zero items? Confirm when it is blank or a bare
  table header.
- False positives: an empty state drawn inside the list component the model treated as one
  state; lists that can never be empty (a fixed menu).

**`ui-dead-end-screen`** (medium for an error screen, low otherwise): a screen in a `ui`
machine (not waiting, loading or terminal, no `has_timeout`) with no transition the person
can take: an error screen with no retry, back or close, or a screen only the system can
move on from. A screen with no way out at all, that is not an error, is left to
`dead-end-state`.
- Verify: look for a close button, back navigation, a link home, or the browser's own back
  doing the right thing. Confirm when the person is stuck.
- False positives: splash and redirect screens (mark them `wait` or `has_timeout`); system
  back gestures the model does not record.

**`ui-destructive-unconfirmed`** (medium): a UI action whose id, event or action says it
deletes, removes, discards, purges, revokes, cancels, unsubscribes or cannot be reversed,
with no confirm step (its start or end state, event, guard or auth names a confirm, dialog,
modal or "are you sure") and no undo (no undo, restore, recover, revert or trash move after
it).
- Verify: is there a confirm dialog, a typed confirmation, or an undo toast the model did
  not hold? Is the action really destructive?
- False positives: `cancel` that only closes a form or dialog with nothing lost; deletions
  that go to a trash the model holds elsewhere. A `cancel` that answers a confirm dialog is
  already left out.

**`ui-friction`** (low; medium past twice the limit): for each `must` capability with a
`reach` expectation, the fewest **user steps** (transitions on channel `ui`) from a UI entry
point (or the expectation's `from`) to it, when that is more than `experience.max_user_steps`
in `config.json` (default 6). Steps the system takes on its own cost nothing. Needs an
accepted mission and expectations.
- Verify: walk the path in the code. Confirm when the person really has to take every step;
  reject when a shortcut (a deep link, a default, a remembered choice) skips some.
- False positives: steps that are optional but modelled as required; a path through a
  first-run flow only new users see.

**`promoted-opportunity`** (low; info for large effort): an opportunity from the diverge
lane that a person promoted (`statemap opportunity promote <id>`). It carries
`source: opportunity`. Unlike the other findings, it is an improvement, not a defect.
- Verify: is the idea sound for this code and mission, and is the evidence right? Confirm
  to send it to the fixers; reject (with a reason) to drop it. Taking the promotion back
  removes the finding rather than counting it as fixed.

## Design (planned features)

Planned fragments (`planned/<id>.json`, schema `statemap.planned/1`) are checked as an
**overlay**: a copy of the model with the plan applied up to each milestone in turn. Every
check above runs on that copy. A finding the plan adds, one that is not there with no
milestone applied, becomes a **design finding**: category `design`, `source: design`, an id
starting `D-`, its original category in `check_category`, and the plan and milestones it
appears in. Design findings live in `model["plans"]`, never in `findings`: they are not
verified, not in tasks.md and never in a fix brief. They are about the plan, so the fix is
to the plan (or the mission), not the code. The real model is never changed.

- Left out on purpose: the `mission-capability` finding for the capability the plan
  serves (it is expected to be unmet until the last milestone; `plan-goal-unreached` covers
  it there).
- What a plan adds: a finding the copy with no milestone applied lacks, one it makes more
  severe, or an invariant already broken in the code that the plan breaks in a further way.
- A milestone with any design finding is **blocked**, and every later one **waiting**: each
  milestone must pass the checks before the next counts as planned.
- **Interim** findings do not block: a finding at milestone k that a later milestone clears
  (a planned state's way onward usually comes in the next milestone, so it looks like a dead
  end until then). They are listed on the milestone as `interim`. Broken invariants and
  security findings are never interim: each milestone ships on its own.
- Verify: there is no code to read. A person reads the design finding against the plan:
  if the check's reading is right, change the plan; if the plan is right and the check is
  not, put the disagreement in the plan's `questions`. Those are listed with the plan
  (`statemap plan status`, the report) for a person to read; a design finding cannot itself
  be marked questioned or dismissed, so it stays until the plan or the mission changes.
  A plan that stays blocked after two rounds back to its planner is left and reported.

Four checks exist only for plans:

**`plan-drops-experience`** (high): an experience item in the accepted mission that binds
states or transitions loses them under the plan: the plan removes one (`removes`), changes a
bound transition (`change: true`) without listing the item in `keeps_experience`, or leaves
it with no path from an entry point.
- False positives: an item whose binding was wrong in the first place; fix the binding in
  the mission rather than keep a state nobody needs.

**`plan-goal-unreached`** (high): with every milestone applied, the capability the plan
serves is still not met: its goal is unreachable through the plan, or reachable only
proving a lower privilege than its `reach` binding needs.
- False positives: a goal bound to the wrong state; rebind it.

**`plan-orphan`** (medium): a planned element that no state the code reaches leads to
through the plan, so no milestone can build it.
- False positives: a machine started by an event the plan does not show; add the emit.

**`plan-clash`** (high): two accepted plans plan the same state or transition id
differently, so the overlay can apply only one of them. Reported in the combined check.
- False positives: none known; rename one, or make one plan build on the other.

**Landed and drift.** Each planned element is compared with the real model on every build:
`pending` (not in the code), `landed` (the code has it as planned; a transition matches by
id, or by the same from and to states and the same event, and must carry every field the
plan sets — event, channel, failure route, entry, emits — with at least the planned auth;
guard and action are free text and not compared) or `drift` (the code
has it, differently: other states, a different kind, weaker auth, a missing emit). A
`change: true` transition stays `pending` until the code carries all of the change, and a
`removes` entry must name something in the model when the plan is drafted. Landed and drifted
elements are left as the code has them in the overlay: the code wins. A milestone whose
elements have all landed is `landed`. The milestone statuses are `ready`, `blocked`,
`waiting` and `landed`. Snapshots keep each plan's milestone statuses and
counts, so `statemap diff` shows plan progress from one scan to the next.

## Deployment

Category `deployment`, ids start `dx-`. These read the repo's deployment files (see
[deploy-guide.md](deploy-guide.md)) and join what they publish to the code. A script derives the scope
(public, cluster, host-local or unknown) from the raw fields; a model's own claim is kept as
`scope_claimed` and a disagreement is reported. Severity applies only when the environment is `prod`
or `unknown` (lower for `unknown`) and the value is `literal` or `resolved`; a `partial` or
`unrendered` value caps a finding at `uncertain`. A deployment finding is confirmed only when the
verifier read both sides, the config lines and the code lines: the verdict lists `config` and `code` in
`sides_read` and its evidence has lines marked each `side`, or `validate` refuses it (a finding with no
handler of its own, such as a published database, takes as its code side the code that uses the service). Severity
is a table in `deploy.SEVERITY`, pinned by a test; [deploy-guide.md](deploy-guide.md) lists it. Edge
auth is credited only inside `dx-` checks; it never raises a move's proven rank, so `auth-bypass-path`
is untouched. Deployment findings are reported with a suggested change and are never fixed
automatically: a wrong config edit can take a service down.

**`dx-exposed-privileged-route`** (critical when the handler reaches a stage that needs a privilege,
else high): a public exposure matches an entry move with no code auth and no edge auth covering it.
A move needs a privilege when the stage it reaches (without leaving through another entry move) has `requires`
above `anonymous`; `high` is the case of a move marked `crosses_boundary` that needs no privilege. A check in the
code counts when it proves at least what is required; a check at the edge counts only on the path its scope shows.
One finding per handler, however many ways in; it names up to three. A `dev`, `test` or `staging` exposure raises
nothing, an unlabelled one is a step lower, and a `partial` or `unrendered` value, an `ambiguous` match or a control
named in `deploy_assume` sets `max_status: uncertain` on the finding, and `statemap verdicts` holds a `confirmed`
ruling on such a finding at `uncertain`. A way in whose publication the files do not say (`unknown` scope, such as a
proxy listener nginx alone cannot show published) is raised the same way, capped, never dropped. A listener-wide
edge check with no stated path scope, and any edge check on an ambiguous match, is not credited.
- Verify: read the handler, the middleware chain and the proxy rule.
- False positives: auth in middleware the extractor missed; an IP allowlist that is really private.

**`dx-internal-published`** (high; critical for a datastore image): a component marked internal (a
database, cache or queue, or a trust zone with no outside callers) has a public scope: a compose port
published on all interfaces, a LoadBalancer or NodePort, an Ingress rule.
An internal component is one by what it is: its image is a datastore, cache or queue (by the image's name, never the
service's name), or every stage of its component is in an `internal`, `private` or `backend` trust zone. A way in
whose publication the files do not say is raised, capped at `uncertain`. One finding per exposure.
- Verify: a loopback bind, a dev-only file, a firewall outside the repo (say so).
- False positives: a port published on purpose for a managed network the repo cannot show.

**`dx-debug-in-prod`** (high; medium when the environment is `unknown`): a debug-on or
verbose-errors setting in a production file, and the code reads that key (`config_reads` in the code's fragment).
A setting nothing reads, a dev override and a setting that is off stay quiet. A templated value, or a setting that
does not say which component it applies to, caps the finding at `uncertain`. One finding per setting and file.
- Verify: that the file really is the production one, and that the code reads the key.
- False positives: a setting a later override turns off.

**`dx-ops-endpoint-exposed`** (high for env, config, stack trace or user data; medium for metrics
labels or topology): a public exposure matches a handler marked `ops_endpoint` whose `data_exposed`
is not `none`, with no check in the code (`code_rank` 0) and none at the edge on the path. A constant liveness `ok`,
a route that checks who is asking, and a route reached only on a cluster network stay quiet. The severity is the
worst of the kinds of data it gives away. One finding per handler.
- Verify: what the handler really returns.
- False positives: a metrics route that proxy rules limit to the cluster.

**`dx-edge-auth-bypass`** (critical when the handler needs a privilege, else high): edge auth
protects a component through one exposure, but another exposure reaches the same handlers with no
edge auth or through an `except` path, and the handler has no code auth. Covers a second Ingress
rule, a directly published port, an unprefixed location and path normalisation (`/admin` against
`/admin/`). A handler the code already checks enough is quiet. For a handler that needs a privilege, the same
way in is also raised by `dx-exposed-privileged-route` (which asks only whether any check stands in front); the
bypass finding says so, so the two are read together. Only a way in that is public or unknown counts, never a
cluster-only port. One finding per handler.
- Verify: that the second way in is real and reaches the same handler.
- False positives: a second way in that only the cluster can use.

**`dx-forwarded-identity-spoofable`** (high): a handler trusts a forwarded-identity header
(`trusts_forwarded_identity`), and its component is reachable by an exposure that does not set or
strip that header. What a rule sets or strips is its `header_policy`; the file must show it, so a rule that
sets the header without the file saying so is a false positive, and a forward-auth or oauth check at the edge on
every such way in caps the finding at `uncertain`. One finding per handler.
- Limit: the check does not match header names, so any set or strip rule silences it (see deploy-guide.md).
- Verify: the proxy rule on every way in, and that the header it handles is the identity header.
- False positives: a header set by a gateway outside the repo (name it in `deploy_assume`).

**`dx-tls-off`** (medium): a public listener serves plain HTTP with no redirect, or the proxy skips
TLS verification to its upstream. Raised only when the file says the listener serves plain text
(`listen.tls` false) and does not redirect (`listen.redirect_to_tls`); a file that says nothing about TLS is not
read as plain HTTP. A `tls-off` setting that is on is the second form.
- Verify: whether TLS is ended by something in front that the repo does not show.
- False positives: an edge load balancer that ends TLS.

**`dx-unmatched-exposure`** (info; a coverage note, never a vulnerability): an exposure with no
handler in the code model, or a handler named by config that does not exist. A missing handler is
raised, for route exposures only (a port that reaches no code, such as a database, is not a route); a route
nothing publishes is informational only, listed by `S deploy list`, and not a finding. It is raised in any
environment.
- Verify: whether the extractor missed the route, or the config is stale.
- False positives: a route registered in a way the extractor cannot see.

**`dx-env-divergence`** (info or medium): the same listener, route or setting is more open in the file labelled
`prod` than in its twin labelled `staging`. Medium when staging has a check at the edge and prod has none; info when the
derived scope is wider, or a debug, verbose-errors, tls-off, expose-metrics, expose-docs or cors-any setting is on in prod
and off in staging. Only labelled files are compared (a `dev` or unlabelled file is not a twin), an unknown scope is
never called more open, and a rule read from a partly known value (a Helm values file) is capped at `uncertain`.
- Verify: that the two files describe the same service, and whether prod is meant to be more open.
- False positives: a staging that is meant to be closed; a twin found by path alone that is a different service.

### What a report must never claim

- "Reachable from the internet." The wording is "published by this config on a public-facing
  mechanism and not blocked by anything in the repo". Cloud firewalls, security groups, NAT and DNS
  are out of sight.
- "Not exposed" or "safe" from absence: only "not exposed by the files read". With no deployment
  files the report says "deployment not assessed", never "no deployment findings".
- "Production", unless a rule (file name, folder, explicit setting) is shown in the evidence;
  otherwise "unlabelled environment".
- A default value as if it were resolved: defaults are shown as defaults.
- That a proxy rule covers a route, unless the rule's path scope is shown.
- That a service is internal-only from its name: only from a cluster-internal service type, a missing
  publish, or a loopback bind.
- Any secret value.

## Adding a check

1. Write a function in `scripts/smlib/checks.py` decorated with `@check("id", "category")`
   that yields `finding(...)`.
2. Add it here with what it means, how to verify it and its false positives.
3. Plant a defect for it in `evals/fixtures/shop` and add it to `expected.json`, plus a
   negative control.
