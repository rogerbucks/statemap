# Document guide: how to turn a procedure, policy or process file into a fragment

Read this together with `extraction-guide.md`: the fragment format, evidence, machine ids
and the rules on secrets and untrusted text are the same. This guide says how prose and
process diagrams map onto states and transitions, so the same checks can find gaps in a
process that they find in code: a step nobody can leave, a wait with no deadline, two
rules that contradict each other, an approval that can be skipped.

## What counts

- **Procedures, SOPs, runbooks, policies, playbooks, specifications, user journeys.**
  Anything that says who does what, in what order, under what conditions.
- **Process diagrams written as text**: BPMN XML, Mermaid (`flowchart`, `stateDiagram`,
  `sequenceDiagram`), PlantUML. These are close to machines already: copy their structure.
- **Not**: reference material with no steps (a glossary, a price list), meeting notes,
  marketing copy. Give these `"machines": []` and `"skipped": "<reason>"`.

## Mapping

| In the document | In the fragment |
|---|---|
| The thing that moves through the process: a claim, a request, a ticket, a case | one machine, `layer: workflow`, `kind: entity`, id `<document path with dots>:<Thing>` |
| The process itself, when no single thing moves | `kind: workflow` |
| A status the thing can be in, or a point where it waits ("awaiting approval") | a state; waiting points are `kind: wait` |
| The end: done, paid, closed, archived | `kind: terminal`; rejected, cancelled or failed ends are `kind: error` |
| A step: "the manager reviews the claim" | a transition, `event` a verb phrase (`manager_review`), `action` what is done |
| A decision: "if over £1,000", "unless urgent", "otherwise" | `guard` (as written) and `guard_expr` (a condition tree, for every branch: amounts, counts, dates, and "unless", "or", "not" as `any` / `not`) on each branch |
| Who may do the step: "only a manager may approve" | `auth: ["manager"]`, using the privilege names in the brief |
| A state only some people may put it in: "approved by a director" | `requires: "director"` on the state |
| Work passing between people or teams: "send it to Finance", "Payroll provides the batch" | `channel: "handoff"`, event the thing handed over (`payroll.monthly_batch`); the sender `emits` it, the receiver's transition consumes it |
| Something that starts the process from outside: "an employee submits a claim" | `entry: true` |
| A deadline: "within 5 working days", "expires after 30 days" | if the document says what happens when it passes: `has_timeout: true` on the waiting state, and that transition. If it only states the deadline: `has_timeout: false`, the deadline in `notes`, and no invented step |
| Asking the person following the procedure to agree or choose: "get the user's yes before sending" | a `normal` state with a transition for yes and one for no or skip, the answer as `guard`; no `auth`, no timeout (see "Asking a person" in the extraction guide) |
| An exception path: "if the receipt is missing, return it" | a transition to its own state, with the guard |
| A step that can go wrong: a payment that can bounce, a check that can fail | `can_fail: true`, and `failure_to` if the document says what happens |
| Systems named: "the expenses system", "the bank" | `channel: "external"` on the steps that reach them |
| "Must", "must never", "only if" | guards and `auth`; also add the sentence to `notes` so the mission can use it |

## A document that describes code is not a second reader or writer

A procedure, README or SKILL.md that explains what a command does, which files it reads or what
a lifecycle table says is **describing** the code, not acting on it. Do not give it a transition
that consumes the same event or file as the code that really reads it: that makes two components
"handle" one event and the checks report a conflict between a program and its own manual. When
the document is the only description of a process (no code), model it as the guide says. When
code in the repo does the same thing, model the document's steps only as far as they add
something the code does not say, and use `notes` for the rest.

Prose such as "a gap closes", "the loop ends" or "the case is closed" about a thing other than the
process itself is not an end state of the process: mark `kind: terminal` only for where the
process finishes.

## Evidence

- `line` is the line in the file where the step, rule or state is stated; `end_line` if it
  runs on. Add `section`: the heading it sits under, as written.
- A rule stated in one section and used in another gets evidence from both.
- **The same step described twice** (a summary table and a detailed section): one
  transition, evidence from both places. **Described twice differently**: two transitions
  with their own evidence and guards. That disagreement is exactly what the review is for;
  do not reconcile it.

## What the documents leave out

Model only what the document says. Do not add the missing rejection path or deadline the
process obviously needs: its absence is the finding. If a step clearly depends on another
document ("see the travel policy"), name it in `notes` and in the transition's `action`.

## A small example

A claims procedure says, at lines 10 to 14 under "Approval":
"The line manager approves or rejects each claim within five working days. Rejected
claims are returned to the employee." It says nothing about what happens after five days.

```json
{"id": "policies.expenses:Claim", "layer": "workflow", "kind": "entity",
 "initial": ["awaiting_approval"],
 "states": [
   {"id": "awaiting_approval", "kind": "wait", "has_timeout": false,
    "evidence": [{"file": "policies/expenses.md", "line": 10, "section": "Approval"}]},
   {"id": "approved", "kind": "normal", "requires": "manager",
    "evidence": [{"file": "policies/expenses.md", "line": 10, "section": "Approval"}]},
   {"id": "returned", "kind": "normal",
    "evidence": [{"file": "policies/expenses.md", "line": 12, "section": "Approval"}]}],
 "transitions": [
   {"id": "approve", "from": "awaiting_approval", "to": "approved", "event": "manager_approve",
    "auth": ["manager"], "source": "observed", "confidence": "high",
    "evidence": [{"file": "policies/expenses.md", "line": 10, "section": "Approval"}]},
   {"id": "reject", "from": "awaiting_approval", "to": "returned", "event": "manager_reject",
    "auth": ["manager"], "source": "observed", "confidence": "high",
    "evidence": [{"file": "policies/expenses.md", "line": 11, "end_line": 12, "section": "Approval"}]}]}
```

The five days are stated, but no step says what happens when they pass. A deadline nobody
acts on does not get the claim out of the waiting state, so it gets `has_timeout: false`
and the checks report it. `returned` has no way out, and
the checks report that too: can the employee resubmit?
