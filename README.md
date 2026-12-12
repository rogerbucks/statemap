# statemap

A Claude Code skill that reviews a codebase of any size by turning it into a **layered
state machine** (solution architecture, workflow, code structure, security), then checks
the machine for missing states, missing links, paradoxes, unhandled errors and security
gaps. Every finding is verified against the code by a strong model, and confirmed
findings become an action list and, on request, fixes.

> **In short**
> 1. statemap reads your code and draws it as small step-by-step pictures: places a thing can be in
>    (*stages*) and the ways it moves between them (*moves*).
> 2. It checks the pictures for things that look wrong, such as a stage nothing leads to, and a second
>    reader opens the code to confirm or rule out each one.
> 3. You get a report anyone can read, with the proof one click away, and a to-do list of what is real.
>
> Every word is explained once in the [glossary](skill/statemap/references/glossary.md).

### How a review runs

```mermaid
flowchart LR
  classDef script fill:#DCE8FA,stroke:#0B57D0,color:#000
  classDef reader fill:#E9DDF7,stroke:#6B3FA0,color:#000
  classDef person fill:#FFF0C2,stroke:#8A5A00,color:#000
  A["List and batch<br/>the files"]:::script --> B["Read each<br/>file, write<br/>a small<br/>picture"]:::reader
  B --> C["A second<br/>reader<br/>re-reads a<br/>sample"]:::reader
  C --> D["Stitch the<br/>pictures<br/>together"]:::script
  D --> E["Zoom out to<br/>business<br/>things, add<br/>security"]:::reader
  E --> F["Run the checks"]:::script
  F --> G["Readers<br/>confirm or<br/>rule out each<br/>finding"]:::reader
  G --> H["Report and<br/>to-do list"]:::script
  H --> I["Fixes, only<br/>if you ask"]:::person
  I --> J["A reviewer<br/>checks<br/>each fix"]:::reader
  subgraph Key["Key:<br/>who does<br/>the step"]
    k1["A script<br/>(same answer<br/>every time)"]:::script
    k2["A model<br/>reading<br/>the code"]:::reader
    k3["Only when<br/>a person<br/>asks"]:::person
  end
```

In words: scripts list and batch the files; readers (models) write one small picture per file, and a
second reader re-reads a sample; scripts stitch the pictures together; readers add the business and
security views; scripts run the checks; readers confirm or rule out each finding; scripts write the report
and to-do list; fixes happen only on request, and a reviewer checks each one. The exact command for each
step is in the stage table in [SKILL.md](skill/statemap/SKILL.md).

### Life of a finding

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

In words: a check spots a possible problem. Reviewers agree it is real (confirmed), say it is not real
(ruled out), or cannot agree (unsure). A confirmed problem gets a fix, the fix is reviewed, and the next
run proves it is gone (solved) or still there (back again). After three failed fixes, a person decides.

## Exact rules

```
inventory ─▶ shard ─▶ extract (per file, fanned out) ─▶ audit sample
   ─▶ build (stitch + architecture) ─▶ lift ─▶ security overlay
   ─▶ analyse (scripted checks) ─▶ verify (+ second opinion, + gaps to audit) ─▶ report + tasks
   ─▶ fix (on request) ─▶ adversarial fix review (defect gone? code more fragile?)
```

- **Models read; scripts decide.** Subagents read one shard of files and write small JSON
  fragments. Stitching, checking and rendering are deterministic Python (standard
  library only), so the same fragments always give the same findings.
- **Any size, and cheap to repeat.** Files are hashed; a re-run re-reads only changed files,
  saves a snapshot per scan and shows what changed since the last one (new, resolved,
  reopened findings, mission changes, files re-extracted against reused). Large files are
  split at function boundaries.
- **Model by risk.** Files with sinks, auth or payment code go to a stronger model;
  trivial files to a fast one. See `skill/statemap/references/model-routing.md`.
- **Plain language, in place.** The report is written for someone with no context, at about a
  12-year-old's reading level: each finding says what is wrong, why it matters, what happens if
  it is left, what to do and how sure we are, with the technical detail below it; each machine
  says what it is and what starts it; every arrow is a numbered path with its condition, also
  listed in words. A key output requirement, enforced by `tests/test_plain.py`. The page works
  with scripting off; one small inline script adds search, filters and expand/collapse.
- **Verified, not just flagged.** Each finding is a candidate until a verifier confirms
  it against the code; critical ones get an independent second verifier.

## Layout

- `skill/statemap/`: the skill itself (what gets installed)
  - `SKILL.md`: the workflow Claude follows
  - `references/`: layers, extraction guide, checks catalogue, model routing, prompts
  - `schema/`: fragment, verdict, fix record, fix review, simplify, opportunity, mission, expectation and planned schemas
  - `scripts/statemap.py`, `scripts/smlib/`: the pipeline
- `evals/fixtures/shop/`: a small app with 24 planted defects and 16 negative controls,
  plus gold fragments; `evals/run_gold.sh` scores the pipeline on it
- `evals/fixtures/notes/`: a small UI with five planted UX gaps and controls, scored by
  `evals/run_ui_gold.sh`
- `evals/fixtures/tasks/`: a task board with one unmet capability, a gold plan and a
  flawed one, scored by `evals/run_plan_gold.sh`
- `tests/`: unit and end-to-end tests

## Use

```
make install            # copy the skill to ~/.claude/skills/statemap (read-only copy)
```

Then ask Claude Code to "review <repo> as a state machine". To drive it by hand:

```
S="python3 skill/statemap/scripts/statemap.py --out /tmp/review"
$S init ~/code/some-repo
$S inventory && $S shard && $S plan
```

### Re-running: what changed since last time

```
$S inventory && $S shard && $S plan   # the plan opens with the cost: files to extract, files reused
$S finish                             # saves a snapshot in <out>/history/ (config `history_keep`, default 20)
$S diff                               # new / resolved / reopened / severity changes, gaps, mission, cost
$S diff --against <snapshot id>       # against an older scan
$S inventory --since main             # scoped: re-extract only files changed since a git ref, plus untracked
```

When a machine's fragment changes, findings in unchanged files that depend on it go back to
candidate with the reason recorded, so they are verified again. A scoped review is marked
as one in the report and the action list.

### Mission: does it do what it is for?

A mission states the outcome, intent, limitations, decision order, actors, capabilities,
invariants, non-goals and context. Write one, or let a subagent derive the likely mission
from the code and accept it. Bind it to the model, and each capability comes back as met,
partly there, missing or not bound, with its reasons and the open findings on its path:

```
$S mission derive          # brief for a subagent: drafts mission.proposed.json
$S mission accept          # after a person has read and edited it
$S mission bind            # brief: binds capabilities and invariants to model ids
$S mission accept-bindings
$S finish && $S mission status
```

### Simplify: what could go?

Checks flag states that behave the same, duplicate handlers, copied machines and repeated
privilege checks. `$S brief simplify <component>` has a subagent read a component and its
tests and propose deletions and merges, each verified before anyone acts on it.

### Diverge lane: experience and opportunities

Checks that reward conformity, a simplify stage that wants fewer states and a mission
derived from existing code all pull a review towards what is already there. The diverge
lane pulls the other way, and keeps its output apart from the defects:

- **Experience in the mission.** An optional `experience` block: audience, qualities,
  signature moments, delight, anti-goals and accessibility. A deriver proposes items only
  from evidence (README, copy, UI text, design docs) and asks about the rest. Items can
  bind the states that carry them, and simplify never proposes merging those away.
- **Experience checks** on UI machines: a slow or failing action with no loading, error or
  success state, a list with no empty state, a screen with no way out, a destructive
  action with no confirm and no undo, and too many steps to a must-have capability
  (`experience.max_user_steps` in the config).
- **Opportunities.** `$S brief opportunities <component>` has a subagent on the strongest
  tier propose bold improvements (new moments, less friction, delight, ideas from products
  of the same kind), each with rationale, evidence, effort and risk. They get their own
  report section and never reach the action list or a fixer until a person runs
  `$S opportunity promote <id>`.

Visual polish (layout, colour, spacing, type) is out of scope: it needs a separate skill
working from the running app.

### Feature planning: design before the code

A feature, or the way from the code to a capability the mission says is missing, can be
drafted as **planned** states and transitions before anything is built, and checked like
the real model:

```
$S plan workback                   # unmet capabilities: anchors from a backward search, a brief per capability
$S plan feature share "A person shares a task"   # a proposed must capability, and a brief for its plan
$S validate --planned              # the subagent's planned/<id>.json
$S plan status                     # milestones, what each moves to met, design findings, landed and drift
$S plan accept <id>                # a person's yes; freezes the milestone numbers
$S build --with-planned            # also writes <name>.planned.statemap.json, the model with the plans applied
```

- **An overlay, not an edit.** Plans live in `planned/` and are merged over a copy of the
  model, every element tagged with its plan id. Findings the plan adds are **design
  findings**, shown in their own report section and never verified, listed or fixed.
- **Milestones that each pass the checks.** Planned elements are ordered by distance from
  real code; each milestone is checked with the earlier ones applied and must pass before
  the next counts. Confidence falls with distance from real code, and is shown.
- **Kept to the mission.** The mission's invariants run over the design, and a plan may not
  drop an experience item that has states bound to it.
- **Tracked as it lands.** Each build marks planned elements landed or drifted, and
  snapshots show plan progress in `$S diff`.

`evals/fixtures/tasks/` is a small task board with one unmet capability, a gold plan that
meets it in two milestones and a flawed plan the checks catch.

### Documents and process flows

`$S init <folder> --documents only` reviews procedures, policies, runbooks and text
process diagrams instead of code (or `include` for both). Steps, decisions, roles,
deadlines and handoffs become states and transitions, and the same checks find dead ends,
missed deadlines, contradictory rules and skippable approvals. `evals/fixtures/expenses/`
is a small expenses procedure with six planted gaps.

### Results MCP server (preview)

A small read-only MCP server answers questions about a finished review (list, one finding, summary) over stdio.
It reads only the built `<name>.statemap.json` files in a folder you name; it never runs the pipeline, never
reads the reviewed repo and never writes. Everything it returns about a finding is marked as untrusted data.
Register it yourself (this repo never edits client settings):

```
claude mcp add statemap-results -- python3 ~/.claude/skills/statemap/scripts/statemap_mcp.py --root /absolute/path/to/review-folder
```

## Develop

```
make hooks    # once: pre-push runs the gate
make check    # ruff, tests, and the fixture evals
make gold     # after editing fixture code: refresh gold fragment hashes
```

No cloud CI: `main` takes only changes whose `make check` passes locally.

## Status

The deterministic pipeline is tested end to end on the fixtures' gold fragments.

The model stages have had two live runs, both on statemap itself, and the measured results
are recorded here (the mission asks for a measured live run before any release tag).

| Run | Findings | Confirmed | Rejected | Rejected share | Uncertain | Open gaps |
|---|---|---|---|---|---|---|
| First, 9 December 2026 | 97 | 28 | 69 | 71% | 0 | not recorded |
| Second, 9 December 2026 | 168 | 33 (1 medium, 8 low, 24 info) | 132 | 79% | 3 | 32 |

Open gaps are real defects the verifiers found that no finding reported. The share of
rejections went up, not down: most rejections are mistakes made in extraction (stored or
recomputed statuses read as unfinished lifecycles, calls through a dispatch table read as
orphans, a synchronous subagent call read as an open-ended wait, the user's own request
read as an unguarded boundary), so the extraction guide was tightened again for those and
the leftover defects the run found were fixed. A third run has not yet measured that effect.
