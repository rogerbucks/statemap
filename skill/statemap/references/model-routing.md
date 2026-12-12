# Model routing: which model does which job

The aim is the best result, not the cheapest. Money goes where a mistake is expensive and
hard to catch later; it is saved where a mistake is cheap or a later stage catches it.

Plain-word names for the jobs and terms used here (stage = `state`, move = `transition`, reader = a
subagent, ruled out = `rejected`, solved = `resolved`) are in [the glossary](glossary.md).

## The tiers

statemap names tiers, not models, so the skill works with any vendor. `config.json` →
`models` maps each job to a tier; change it there.

| Tier | Claude model today | Use for |
|---|---|---|
| `fast` | Haiku | short, simple, low-risk reading |
| `mid` | Sonnet | careful reading and writing at volume |
| `strong` | Opus | judgement, synthesis across files, adversarial review |
| `deepest` | Fable. If it is not available, see "When `deepest` is not available" below | exactly four jobs, listed under "When `deepest` is used" |

### When `deepest` is used

One rule: `deepest` is for a job where a wrong call is costly and nothing later recovers it. In the
config these are the four `deepest` entries and no others:

- `security_critical`: the security pass on components with critical files
- `verify_second`: the independent second verifier on critical findings and on high security or deployment findings
- `review_critical`: the fix review of critical or security fixes
- `opportunities`: the opportunities pass (5d)

Every other job uses `fast`, `mid` or `strong`, as the job table says. SKILL.md and the job table
repeat this list; if the config changes, change all three.

Deployment context adds three config entries and none of them is `deepest`: `extract_deploy_light`
(`fast`, a small low-risk deployment file), `extract_deploy` (`mid`, the rest) and `deploy_join`
(`strong`, judgement about which service runs which code, where the config does not say). The join
itself is a script. The list of four `deepest` jobs stays four: deployment context extends only the rule of who gets
a second verifier (high deployment findings, as high security findings already do), and a second verifier of a
deployment finding, like the first, reads both sides.

### When `deepest` is not available

- **Every `deepest` job except the second verifier** runs on `strong` (Opus) at high effort.
- **The second verifier must stay independent of the first**, which already ran on `strong`. The same
  tier on the same brief is not a second opinion, it is a rerun. So the second verifier runs in a
  fresh subagent that never saw the first ruling, at high effort, **and** its brief is the `--second`
  one, which tells it to try to refute the claim before it confirms it. If a different model of the
  `strong` tier or a different vendor's model is available, use that instead.

The orchestrating session (the one following SKILL.md) should be `strong`: it decides
scope, reads subagent reports, retries failures and writes the summary.

## Job by job

| Stage | Job | Tier | Why |
|---|---|---|---|
| 0, 1, 3, 6a, 7 | init, inventory, shard, build, analyse, finish (tasks, render) | none (scripts) | Deterministic work must not be left to a model: the same input gives the same model and the same findings. |
| 2 | extract **light** shards | `fast` | Small files with no routes, enums, state words, concurrency or security words. Little to miss; misses are caught by the audit sample. |
| 2 | extract **standard** shards | `mid` | Most code. Needs reliable reading of guards, failure paths and event names; this is where the bulk of tokens go, so it is the tier where cost and quality balance. |
| 2 | extract **critical** shards | `strong` | Files with sinks (SQL, shell, eval, deserialisation), heavy auth or payment vocabulary, or routes that touch security. A missed auth check or sink here is a missed critical finding that nothing later recovers. Shards are half size so the model reads more carefully. |
| 2 | extract **documents** | by risk, as for code: `strong` for procedures about money, access or personal data with many rules | A missed "unless" or a role read as the wrong privilege hides exactly the contradictions and skipped approvals the review is for. Short notes with few rules go to `fast`. |
| 2b | **audit** a sample of extractions | `strong` | Verification only removes false positives; it cannot find what extraction missed. A stronger model re-reading about 10% of files measures and repairs recall. The sample is stratified (half critical, the rest standard and light) and seeded by file hashes, so recall is measured on every tier and the same code gives the same sample. |
| 4 | **lift** to the workflow layer | `strong` | Synthesis across a whole component: declared versus observed moves, links between layers. Errors here create false cross-layer paradoxes. Few jobs (one per component), so the cost is small. |
| 5 | **security** overlay | `strong`; `deepest` for components with critical files | Working out which checks really apply to a route (middleware, router guards, method-specific decorators) is where weaker models over-trust names like `require_user`. |
| 5b | **derive** the likely mission from the code and docs | `strong` | Reading intent across a whole repo and saying honestly how sure it is. A weaker model states guesses as facts, and a wrong mission makes every later mission finding wrong. One job per review; a person accepts it. |
| 5b | **bind** the mission to model ids | `strong` | Deciding which machine and state is the capability is judgement across the model. Whether it holds is left to the script. |
| 5c | **simplify** pass per component | `strong` | Judging what is truly dead or duplicated needs reading callers across the repo and knowing when two similar pieces change for different reasons. A weaker model proposes deleting things that are used dynamically, which is worse than proposing nothing. |
| 5d | **opportunities** pass per component (the diverge lane) | `deepest` | Proposing what a product could become, from its model, its mission's experience block and its confirmed findings, is the most open-ended judgement in the review. A weaker model either repeats the findings or offers generic advice ("add onboarding"). Few jobs, optional, and none of their output becomes work until a person promotes it, so the cost is bounded and spent where taste matters. |
| 5e | **plan** a feature or **work back** to an unmet capability (planned fragments) | `strong` | Designing the missing hops from a real anchor to a goal, under the mission's invariants and experience, is judgement across the model. The scripts find the anchors, order the milestones, run the checks and work out confidence, so the model only designs; a weaker one drafts hops that do not fit the code's routes and auth. One job per capability, and a person accepts each plan. |
| 6b | **verify** every candidate finding | `strong` | Adversarial reading against the code. Rejecting false positives well is what makes the report trustworthy. A deployment finding is read on both sides, the config lines and the code lines, and a `confirmed` ruling without both is refused. |
| 6b | **second verify**: critical findings, and high security or deployment findings | `deepest`, independently (see "When `deepest` is not available") | Two independent rulings; if they disagree the finding becomes `uncertain` for a person to settle. Catches both a false alarm and a wrongly dismissed real one on the findings that matter most. |
| 6d | **explain**: how each confirmed or uncertain finding with no account yet comes about, read from the code (optional) | `strong` | Reads the code behind each step of the path and says what lets it happen and what should have stopped it. A wrong account misleads the person fixing it, and nothing later checks it. |
| 6c | **audit again** on files where verifiers saw a missed defect | `strong` | Verifiers notice real defects while reading around a finding. Feeding those back to a re-read fixes the miss in the model, so it is checked and verified like any other finding. |
| 8b | **adversarial fix review**: does the fix remove the defect, and is the code more fragile? | `strong`; `deepest` for critical or security fixes (`review_critical`) | Fixers are on the cheaper tier and grade their own work. A hostile, read-only reviewer on a stronger tier catches fixes that patch one path, hide the symptom or add brittle special cases, before the re-run. A rejected fix goes back with reasons. |
| 8 | **fix** confirmed findings | `mid`; `strong` for critical, security or paradox findings | Most fixes are small and local. Security fixes and contradictions between layers need judgement about intent, so they get the stronger tier. |

## Why not one model for everything

- **All `strong`:** best extraction, but stage 2 is most of the spend and most files are
  ordinary. The audit sample shows whether `mid` extraction is good enough; raise
  `extract_standard` to `strong` if the audit keeps finding misses.
- **All `mid`:** fine for extraction, but verification and security need a model that
  argues with the evidence, not one that agrees with the claim in front of it.
- **`fast` for verification:** the worst saving. A weak verifier confirms whatever it is
  shown, and the report becomes a list of confident false positives.

## Tuning from evidence

- **Audit reports many misses on `mid` shards:** raise `extract_standard` to `strong`, or
  lower `shard_tokens` so each agent reads less.
- **Verifiers reject more than about a third of findings, mostly as model gaps:** the
  extraction tier is too low or the guide is unclear for this codebase; audit more.
- **Second verifiers disagree often:** keep `deepest` on; the disagreements are the
  findings a person must look at.
- **Small repo (under ~50 files):** set every extraction tier to `strong`; the cost difference is
  small. The judgement stages (verify, security, lift, plan) already use `strong` or
  `deepest`, so nothing else changes.

## Effort

Where the tool lets you set reasoning effort: high for verify, second verify, security
and audit; default for extract and fix.
