# Glossary: every term once, in plain words

Each word the tool uses is explained here once. The **code word** is the exact word you will see in
commands, files and schemas; it never changes. The plain meaning is for a person who has not read the code.

**In short:** statemap turns code into small step-by-step pictures (machines made of stages and moves),
checks the pictures for things that look wrong (findings), and has a second reader confirm each one. This
page says what each word means. Back to the [README](../../../README.md), [SKILL.md](../SKILL.md),
[layers](layers.md) or [checks](checks.md).

## The picture

- **Stage** (code word: `state`): one place a thing can be in, such as "waiting", "saved" or "failed".
- **Move** (code word: `transition`): a way to get from one stage to another, such as "when the payment
  clears, go from *waiting* to *paid*". Every move has a number in the report so you can find it.
- **Machine** (code word: `machine`): the stages and moves of one thing, like one function, one order or one
  screen. A report section is one machine.
- **Layer** (code word: `layer`): how far you are zoomed in. There are four: the whole system
  (`architecture`), the business things (`workflow`), the functions (`code`) and who may do what (`security`).
- **Guard** (code word: `guard`): the condition that must be true for a move to happen, copied as the code
  writes it. Its tree form is a *condition* (below), which the report shows as "all of these", "any one of
  these" and "not".
- **Condition** (code word: `guard_expr`): a guard written as a small tree, so a computer can reason about
  it. Its leaves are comparisons ("total is more than 100") or a call the review cannot look inside
  ("is_admin(user)"); the branches are *all*, *any* and *not*, nested as deep as the code is. A comparison
  can set one variable against another (code word: `var2`, "used is less than limit"), and can say the variable
  is a whole number (code word: `int`, a count or a length), so "more than 0 and less than 1" is ruled out.
- **All of these** (code word: `all`): a group of conditions that must every one be true (AND).
- **Any one of these** (code word: `any`): a group where at least one condition must be true (OR).
- **Not** (code word: `not`): true exactly when the condition inside it is false.
- **Overlap** (code word: `nondeterministic-transition`): two moves from the same stage on the same event
  whose conditions can both be true at once, so nobody knows which one wins. The report gives an example,
  such as "total = 20 and region = EU".
- **Could not decide** (code word: `undecided`): the condition is too big or too odd for the checks to settle
  (for example, a comparison of dates written as text). It is never read as "no overlap": a reviewer reads it.
- **Label** (code word: `label`): a short plain phrase for a stage or a move, written by the reader who
  looked at the code. Without one, the report words the code name itself and marks it "auto-worded".
- **Evidence** (code word: `evidence`): the file and line of code that a stage, move or finding comes from.
  "Check this" in the report shows it.

## Reading the code

- **Fragment** (code word: `fragment`): the small file one reader writes about one source file (or one
  pass): its machines, stages and moves. Many fragments are stitched into the whole picture.
- **Shard** (code word: `shard`): a batch of files handed to one reader at a time, so nobody has to hold the
  whole codebase in their head.
- **Extract** (code word: `extract`): the first read of the code, file by file, that writes the fragments.
- **Audit** (code word: `audit`): a second reader re-reads a sample of files to see what the first one missed.
- **Lift** (code word: `lift`): a reader steps back from the functions and describes the business things
  (an order, a sign-up) that the functions carry out. It adds the workflow layer.
- **Gap** (code word: `gap`): a real problem a verifier noticed that no check had reported. It is sent back
  to the audit. Its states are `open`, `covered` (now in the picture) and `dismissed` (not real).

## Checking

- **Check** (code word: `analyse`, the command that runs them): a rule the scripts run over the picture to spot something that looks
  wrong, such as a stage nothing leads to. Checks are deterministic: the same picture gives the same result.
- **Finding** (code word: `finding`): one possible problem a check spotted. It starts as a guess.
- **Verifier** (code word: `verifier`): a reader that opens the code and judges one finding.
- **Verdict** (code word: `verdict`): the verifier's answer for a finding: real, not real or not sure.

## What happens to a finding

These are the status values you will see. The exact rules are in [checks.md](checks.md).

- **Candidate** (code word: `candidate`): a check spotted it and nobody has judged it yet.
- **Confirmed** (code word: `confirmed`): the verifier agrees it is real.
- **Ruled out** (code word: `rejected`): the verifier says it is a false alarm. It is kept, collapsed, with
  the reason.
- **Unsure** (code word: `uncertain`): the verifiers disagree, or cannot settle it.
- **Fixed** (code word: `fixed`): a fix was made and is waiting for a re-run and a review.
- **Solved** (code word: `resolved`): a re-run shows the problem is gone from the code.
- **Back again** (code word: `reopened`): it was fixed or solved, but a re-run found it again.
- **A person decides** (code word: `needs_decision`): the fix was turned down three times, or the fixer said
  a person must choose. No more fixes are tried until someone does.

## Running it

- **Mission** (code word: `mission`): what the system is for. The report says whether each thing it is
  meant to do is there and working.
- **Snapshot** (code word: `snapshot`): a saved copy of one scan's results, so the next scan can say what is
  new, solved or back again.
- **Bundle** (code word: `bundle`): the files one scan writes: the model, the report, the style and the
  task list. The report is made from the model and is never edited by hand.

## Deployment

- **Deployment file** (code word: `deploy_kind`): a file that says how the program is run and what it publishes,
  such as a compose file, a proxy config or a Procfile. It is read, never run or rendered.
- **Exposure** (code word: `exposures`): one way in that a deployment file publishes: a route, a port or a
  listener. The exposure map in the report joins each one to the code that answers it.
- **Public-facing** (code word: `public`): published on all addresses, through a load balancer or through an
  ingress rule. It is what the files publish, not proof that anyone can get there.
- **Edge check** (code word: `edge_auth`): a sign-in or permission check in the proxy or gateway in front of
  the program. The report credits one only where a file shows it, and says where it applies.
- **Environment** (code word: `env_basis`): which setup a deployment file is for, such as prod or dev. It is
  named only by a rule shown beside it, such as the file name; otherwise it is "unlabelled".
