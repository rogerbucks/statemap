# Plan: deployment context for statemap (merged)

Read-only planning. Nothing in the repo was edited. All repo paths are relative to the statemap repo root. The plan names nothing private: fixtures are invented, with example hosts and documentation address ranges only.

## Summary

Deployment context adds a way to read a repo's deployment files (compose, Kubernetes, Helm values, nginx, Caddy, Traefik, Terraform gateways, Procfile, platform files) and join what they publish to the existing code model, so each exposed route or port is matched to its handler and its auth. The spine is the "mvp" plan's order of work (a one-rule fixture, then the join with its first two checks, then the rest), because it proves value soonest and has a clear stop point. It is built on the "fit" plan's integration, because that matches how the code really works: facts go into ordinary fragments through the existing inventory, shard, brief and validate path, the join is a pure script, and models only extract and verify. From the "risk" plan it takes the guardrails that make the findings honest: every fact carries environment, resolution and confidence; a list of claims the report must never make; a coverage statement; and a rule that a deployment finding must cite both a config line and a code line. Core (M0 to M4) is about 4 sessions (estimate); M1 and M2 alone (about 2 sessions) are a demonstrable go or no-go point.

## Scoring of the three inputs

- **mvp:** proves value soonest (best), join correctness medium (fuzzy fallback but thin on route mounting), honest verification medium, fit medium (adds a new fragment kind and a parallel loader), cost lowest. Used as the spine for milestone order and the stop point.
- **risk:** join correctness and honest verification best (resolution states, never-claim list, ambiguity capped), fit weakest because it assumes deterministic parsers per format, and the repo is standard library only with no YAML or HCL parser. Cost highest per format. Used for guardrails only.
- **fit:** best fit and best join design (script recomputes scope; model's own claim kept and disagreement reported; evidence-echo check; verdict `sides_read`). Cost is inflated by the full-scope formats and report work. Used for the integration and the schema, with its scope trimmed.

## Verified against the repo

- Pipeline code: `skill/statemap/scripts/smlib/` has `inventory.py` (`LANGUAGES`, `IGNORED_DIRS`, `TEST_DATA_DIRS`, `run_inventory`, `risk_tier`), `shard.py` (`brief_extract`, `brief_pass`, `pass_state`, `needs_second_opinion`, `brief_verify`, `dispatch_plan`), `model.py` (`stitch`, `lift_architecture`, `build`), `checks.py` (`@check`, `auth_rank`, `proven_rank`, `auth_covers`, `_boundary`, `_auth_bypass`), `validate.py` (`check_fragment`, `check_verdict`, `secret_hits`, `_evidence_errors`, `PASS_PREFIXES`), `cli.py` (`cmd_inventory`, `cmd_brief`, `cmd_build`, `cmd_analyse`, `cmd_status`, `cmd_plan`, `cmd_eval`), `render.py`, `plain.py`, `terms.py`, `util.py` (`DEFAULT_CONFIG` with `models`).
- Schemas: `skill/statemap/schema/fragment.schema.json`, `verdict.schema.json` (required `schema`, `finding`, `verdict`, `reason`; closed).
- Docs and briefs: `skill/statemap/SKILL.md` (stage table, steps 0 to 8), `references/checks.md` (ends with "Adding a check"), `layers.md`, `extraction-guide.md` (the route convention is `METHOD /path` as written, around line 175), `model-routing.md`, `references/prompts/extract.md`, `verify.md`.
- Evals: `evals/run_gold.sh`, `evals/fixtures/shop/{repo,gold/fragments,make_gold.py,expected.json}`; `Makefile` targets `check`, `eval`, `gold`. `evals/fixtures/edge` does not exist yet (new). `tests/test_live_run_2.py` to `test_live_run_4.py` exist, so a new one would be `test_live_run_5.py`.
- Facts that shape the design:
  - The repo is standard library only; no YAML or HCL parser exists. Deployment files are therefore read by models, and scripts check what they claim.
  - Pass fragments (`_lift/`, `_security/`) already have `covers` hashes and staleness (`PASS_PREFIXES`, `pass_state`). Ordinary fragments are per file and go stale on file hash.
  - `needs_second_opinion` currently selects critical, or high within category `security`; a deployment category must be added there or high findings get no second opinion.
  - The `unguarded-boundary` text already says "reject if infrastructure provides the check". Today that is a verifier's guess; this work turns it into evidence.
  - `.yaml`, `.yml`, `.toml` and `.tf` are already in `LANGUAGES`, so compose and Kubernetes files are read as ordinary code today; `Dockerfile`, `Procfile`, `nginx.conf`, `Caddyfile` and `.env*` are not classified.
  - `evals/fixtures` is in `TEST_DATA_DIRS`; existing fixtures work because they are passed to `init` by path. A test must confirm deploy files are still seen there.

## Design decisions

- **Models extract, scripts join and judge.** A model reads each deployment file and writes facts. A pure script joins them to the code model and runs the checks. Nothing in the join is a model's judgement.
- **Facts go in ordinary fragments as optional arrays,** not a parallel fragment kind. One file gives one fragment, staleness comes free from the file hash, and the existing loader, validator and wave logic apply. The cross-file work (an nginx upstream naming a compose service) happens in the join, on stitched facts.
- **Deployment is an overlay on the architecture layer, not a fifth layer.** The layer enum stays at four, so render, plain, viewer and terms are not disturbed. `layers.md` gains an "Exposure (an overlay)" section.
- **The script recomputes scope.** The model records raw fields (published, bind, service type, CIDR, ingress class). A script derives `public`, `cluster`, `host-local` or `unknown`. The model's own claim is kept as `scope_claimed` and a disagreement is reported.
- **Every deployment fact carries four things:** provenance (file, lines, `quote`), environment (`prod`, `staging`, `dev`, `test`, `unknown`, plus the rule that decided it), resolution (`literal`, `resolved`, `partial`, `unrendered`) and confidence.
- **Nothing is rendered or run.** No `helm template`, `terraform plan`, `docker compose config` or `kubectl`. Templated values are recorded as unrendered and findings from them are capped at `uncertain`.
- **Findings are never auto-fixed in v1.** Stage 8 skips category `deployment`; the report gives a suggested change.
- **Absence is not safety.** With no deployment files the report says "deployment not assessed", never "no deployment findings".

## New schema (all additive; existing fragments and fixtures stay valid)

- **`fragment.schema.json`, optional top-level arrays:**
  - `exposures[]`: `id`, `kind` (`route`, `port`, `listener`), `source_kind`, `env` and `env_basis`, `host`, `path`, `match` (`exact`, `prefix`, `regex`), `methods`, `rewrite`, `listen {port, bind, protocol, tls}`, `published`, `service_type`, `cidr`, `target {service, port}`, `via[]`, `edge_auth {kind, name, applies_to, except}`, `scope_claimed`, `resolution`, `quote`, `evidence`, `confidence`.
  - `deploy_services[]`: `name`, `image`, `ports`, `networks`, `env_refs` (names only, never values), `component_hint`, `evidence`.
  - `deploy_settings[]`: `key`, `kind` (`debug`, `expose-metrics`, `expose-docs`, `cors-any`, `tls-off`, `verbose-errors`, `other`), `value_class` (`on`, `off`, `unset`, `templated`), `env`, `applies_to`, `quote`, `evidence`.
- **Transition fields, optional:** `route {method, path}` (the join key; falls back to the existing `METHOD /path` event convention, marked fuzzy), `mount` (router prefix), `ops_endpoint` (`health`, `metrics`, `docs`, `debug`, `admin-ui`), `data_exposed` (`env`, `config`, `metrics-labels`, `stack-trace`, `user-data`, `internal-topology`, `none`), `trusts_forwarded_identity`.
- **Derived, never extracted:** `model["exposure_join"]`, written by the join. Per exposure: derived scope, whether it agrees with the claim, matched handlers with match quality (`exact`, `prefix`, `pattern`, `ambiguous`), edge auth, strongest code auth, and an `unresolved_reason`. A fragment that carries it is rejected.
- **`verdict.schema.json`:** `sides_read` (`config`, `code`), and evidence entries gain a `side`. A `deployment` finding cannot be confirmed unless both sides are present.
- **`util.py` `DEFAULT_CONFIG`:** `deploy` (`off`, `auto`, `only`), `deploy_map` (service to component override), `deploy_env_default` (`unknown`), `deploy_assume` (named external controls, from config only), and `models` keys `extract_deploy_light`, `extract_deploy`, `deploy_join`.
- **Secrets:** deployment files are the likeliest place for them. Values are never copied; settings record `value_class`. `.env*` files are keys only, with a small allowlist of non-secret keys (for example a debug flag) whose values are kept. The existing `secret_hits` in `validate.py` runs on every deployment array.

## Milestones

Estimates are estimates. One session is about 3 to 4 hours.

### M0. Contract, docs, one-rule fixture (about 0.5 session)
- **Goal:** fix the contract before code, so tests are written against it, and prove the schema change is additive.
- **Done-test:**
  - `make check` passes with the schema changes alone and the shop, notes, tasks and expenses results are unchanged.
  - New schema tests: each required field of an exposure rejected when removed; a fragment carrying `exposure_join` rejected.
  - A doc test finds every new check id documented in `references/checks.md`.
  - A staleness test: a deployment file whose hash changed marks its fragment stale.
- **Not in the guard:** there is no expenses eval (the Makefile only generates its gold), so the "expenses unchanged" part of the done-test is not checked; the guard is shop, notes (UI) and tasks (planning). The staleness test is a regression pin on the existing hash rule.
- **Hardening added in review:** a bare-value scan of `quote`, own-file evidence, and bounds on ports, methods, paths and regex paths in `validate`; config model tiers checked. M1 adds the deployment-file kind refusal and the quote echo check. `SKILL.md` carries a reference line and the config keys now; its model-routing wording waits for M3.
- **Files:** `skill/statemap/schema/fragment.schema.json`, `skill/statemap/schema/verdict.schema.json`, `scripts/smlib/validate.py`, `scripts/smlib/util.py`, `references/layers.md`, `references/checks.md`, new `references/deploy-guide.md`, `tests/test_deploy_validate.py` (new).

### M1. Inventory, shard, brief, validate: deployment files reach a fragment (about 1 session)
- **Goal:** a deployment file is classified, sharded on its own, extracted by a model brief and validated, including a check that the model did not invent it.
- **What:**
  - `inventory.py`: name and glob rules (`Dockerfile*`, `docker-compose*`, `compose*`, `Procfile`, `nginx*.conf`, `Caddyfile`, `traefik*`, `fly.toml`, `vercel.json`, `app.yaml`, `serverless.y*ml`, `*.tf`, `*.tfvars`, Helm `values*`, and any yaml with `apiVersion` and `kind` near the top). Entries get `deploy_kind` and an environment guess with its basis. Deployment classification wins over `LANGUAGES`. `.env*` becomes keys only. Deployment files in folders such as `deploy`, `infra`, `k8s`, `charts` are kept even where `IGNORED_DIRS` would drop them.
  - `shard.py`: deployment files in their own shards, grouped by folder; tier by signals (auth blocks, `0.0.0.0`, ingress go higher); new `brief_extract` branch for deployment shards; a line-preserving redacted copy under the run folder that the brief points at; `dispatch_plan` lists them.
  - New `references/prompts/extract-deploy.md`, and the per-format cheat sheet in `references/deploy-guide.md` (formats in the fixture first).
  - `validate.py` evidence-echo check: the `quote` must appear, whitespace-normalised, in the cited lines, and any port or path field must appear in the quote, so a hallucinated exposure is refused. Secret scan on config values.
  - **Recorded deviations (M1 review):** a `resolved` exposure is not held to its ports and paths, because it followed a variable to a value that is not on the cited line; the join (M2) must treat a resolved port as lower confidence. Redaction is by shape (URL credentials, secret-named keys, flags, auth headers, nginx `set`, basic-auth hashes, block scalars), so a secret in a shape not listed can still reach the copy; the hidden-value check refuses only values hidden as secrets, as whole words.
- **Done-test:**
  - Inventory on the `edge` fixture lists every deployment file with the right `deploy_kind` and environment, and the four existing fixtures give identical inventories and shard counts.
  - A gold fragment with a wrong port or a fabricated quote is refused.
  - A secret-shaped config value is refused; a seeded secret in a compose file is caught.
  - Deployment files inside `evals/fixtures` are still seen (the `TEST_DATA_DIRS` trap).
- **Files:** `scripts/smlib/inventory.py`, `scripts/smlib/shard.py`, `scripts/smlib/validate.py`, `scripts/smlib/cli.py`, new `references/prompts/extract-deploy.md`, `references/extraction-guide.md` (route and mount convention), `references/prompts/extract.md`, `tests/test_deploy_inventory.py` (new), new fixture `evals/fixtures/edge/{repo,gold/fragments,make_gold.py,expected.json}`.

### M2. The join and the first two checks (about 1 session) - the go or no-go gate
- **Goal:** the smallest slice that proves the idea: an exposed route matched to its handler, and one finding that needs both sides.
- **What:** new `scripts/smlib/deploy.py` (pure functions): path normalisation (`{id}`, `:id`, `<int:id>`, `[id]`), nginx location modifiers and Kubernetes `pathType`, prefix strip and add, longest prefix wins, scope derivation, service-to-component mapping (with `deploy_map` override), edge-auth accounting. Hook it into `build` in `model.py` after `lift_architecture`; stitch carries the new arrays. `S deploy list` shows exposures, scope, matched handlers and edge auth. Checks: `dx-exposed-privileged-route` and `dx-unmatched-exposure`. Add `needs_second_opinion` for deployment findings at high or above. A line in `Makefile` `eval` and a new `evals/run_deploy_gold.sh`, modelled on `evals/run_gold.sh`.
- **Done-test:**
  - `make eval` prints that the `edge` fixture passes: the planted admin route found, the proxy-authed route and the in-code-auth route quiet.
  - Join unit tests cover the match table above, `ambiguous` is reported and never forced, and an unmatched exposure yields an `unresolved_reason`.
  - A reached-count assertion: every planted exposure matched to the expected handler, so a join regression fails even when no check fires.
  - No deployment files gives "deployment not assessed", not a clean result.
  - A mis-extraction variant (wrong scope claim) is caught as a `scope_claimed` disagreement.
- **Files:** new `scripts/smlib/deploy.py`, `scripts/smlib/model.py`, `scripts/smlib/checks.py` (or a new `scripts/smlib/checks_deploy.py` imported by it), `scripts/smlib/shard.py`, `scripts/smlib/cli.py`, `references/checks.md`, `Makefile`, `evals/run_deploy_gold.sh` (new), `tests/test_deploy_join.py` (new), `tests/test_deploy_checks.py` (new).

### M3. Remaining checks and verification gating (about 0.75 session)
- **Goal:** the full check set, and the "both sides" rule made mechanical.
- **What:** the other checks below; `verdict.schema.json` `sides_read` plus the rule in `validate.check_verdict` and `cmd_verdicts` in `cli.py`; verify-brief additions in `references/prompts/verify.md` (open the config lines and the handler lines, and name any control outside the repo that could change the answer); severity table as data so tests pin it; `unguarded-boundary` notes when a matched exposure proves edge auth, to avoid double reporting; `references/model-routing.md` job rows; `deepest` stays at four jobs, with the second-opinion rule extended (update the three places that describe it: `SKILL.md`, `model-routing.md`, `util.py` comments).
- **Done-test:** every check has at least one planted defect and one negative control in `edge/expected.json`; `make eval` passes; a `confirmed` verdict with one side is refused; finding ids are stable across two runs; environment and `partial` severity caps tested.
- **Files:** `scripts/smlib/checks.py`, `scripts/smlib/validate.py`, `scripts/smlib/cli.py`, `scripts/smlib/shard.py`, `schema/verdict.schema.json`, `references/prompts/verify.md`, `references/checks.md`, `references/model-routing.md`, `SKILL.md`, `evals/fixtures/edge/*`.

### M4. Report, plain language, wording guard (about 0.75 session)
- **Goal:** the exposed surface is readable and every row is inspectable.
- **What:** an Exposure map in `render.py` (Internet, then edge with an auth badge, then service, then handler), built for each environment, in the house palette (colour only where it means something, always with a word), at three altitudes (Overview, Working hides clean rows, Full shows raw fields and scope derivation). Every row opens its config line and handler line in place, with the same detail as a linked list when scripting is off. `plain.py`, `terms.py` and the glossary gain plain wording for each new term and check id. `cmd_status` and `cmd_plan` mention deployment, and a `deploy_coverage` line says what was read, what was partial and what was not read. A wording test greps rendered reports for "internet", "safe" and "production" without a qualifying evidence field.
- **Done-test:** the `edge` report shows the map, each finding links to both lines; the existing accessibility and geometry tests pass; glossary test finds each new term defined once; report reads and prints with scripting off.
- **Files:** `scripts/smlib/render.py`, `scripts/smlib/plain.py`, `scripts/smlib/terms.py`, `skill/statemap/glossary/`, `references/glossary.md`, `scripts/smlib/cli.py`, `tests/test_deploy_render.py` (new), `SKILL.md` (new stage row "2d deploy" in the table and a safety-rules line that deployment files are untrusted data and never rendered or run).

### M5. Wider formats and a live run (about 1 to 1.5 sessions; can be split off after the gate)
- **Goal:** the remaining formats, and an honest measure of the extraction half.
- **What:** a second fixture `evals/fixtures/cluster` (Kubernetes, Helm values and prod overlay, a Terraform load balancer and gateway, `serverless.yml`, `fly.toml`, `vercel.json`, Caddy, Traefik, Procfile, `app.yaml`), one worked example per format in `references/deploy-guide.md`. A live run on both fixtures without gold fragments, recorded as `tests/test_live_run_5.py` follows the earlier live-run pattern: planted found, confirmed against raised, and false positives after verification, each classed as extraction, join or verifier error. End with a written go or no-go on whole-estate scanning.
- **Done-test:** `run_deploy_gold.sh` passes both fixtures; every format listed has at least one exposure in a gold fragment; live recall is at or above the earlier live runs, or the gap is explained; no negative control becomes a confirmed finding.

Total core M0 to M4: about 4 sessions (estimate). With M5: about 5 to 5.5. The earlier 2 to 3 session estimate holds only for M0 to M2 plus a cut-down M3; the plan does not hide that.

## New checks (category `deployment`, ids prefixed `dx-`)

Each gets a `references/checks.md` entry with meaning, how to verify, and expected false positives, per "Adding a check". Severity applies only when the environment is `prod` or `unknown` (lower for `unknown`) and the value is `literal` or `resolved`; `partial` or `unrendered` caps at `uncertain`.

- **`dx-exposed-privileged-route`** (critical if the handler reaches a state that requires a privilege, else high). A public exposure matches an entry transition with no code auth and no edge auth that covers it. Verify: read the handler, middleware chain and proxy rule. False positives: auth in middleware the extractor missed; an IP allowlist that is really private.
- **`dx-internal-published`** (high; critical for a datastore image). A component marked internal (database or cache or queue, or an internal trust zone with no external callers) has a public scope: compose publish on all interfaces, LoadBalancer, NodePort, an Ingress rule. Verify: loopback bind, dev-only file, firewall outside the repo (say so).
- **`dx-debug-in-prod`** (high; medium when environment is `unknown`). A debug-on or verbose-errors setting in a production file, and the code actually reads that key. A dev override stays quiet.
- **`dx-ops-endpoint-exposed`** (high for env, config, stack trace or user data; medium for metrics labels or topology). A public exposure matches a handler marked `ops_endpoint` whose `data_exposed` is not `none`. A static liveness `ok` stays quiet.
- **`dx-edge-auth-bypass`** (critical when the handler needs privilege, else high). Edge auth protects a component through one exposure, but another exposure reaches the same handlers with no edge auth or through an `except` path, and the handler has no code auth. Covers a second Ingress rule, a published direct port, an un-prefixed location, and path normalisation (`/admin` against `/admin/`).
- **`dx-forwarded-identity-spoofable`** (high). A handler trusts a forwarded-identity header, and its component is reachable by an exposure that does not set or strip that header.
- **`dx-tls-off`** (medium). A public listener serves plain HTTP with no redirect, or the proxy skips TLS verification to its upstream.
- **`dx-unmatched-exposure`** (info; a coverage note, never a vulnerability). An exposure with no handler in the code model, or a handler named by config that does not exist. Missing handler is raised; an unexposed route is informational only.
- **`dx-env-divergence`** (info or medium, M5). The same listener or setting is more open in production than in staging.
- **Existing checks:** `auth-bypass-path` is untouched, because edge auth must never raise a transition's proven rank in the code model; edge credit is applied only inside `dx-` checks. `unguarded-boundary` gets a suppression note where a matched exposure proves edge auth.

## What a report must never claim (goes into `checks.md`, `verify.md`, the report footer)

- "Reachable from the internet." The wording is "published by this config on a public-facing mechanism and not blocked by anything in the repo". Cloud firewalls, security groups, NAT and DNS are out of sight.
- "Not exposed" or "safe" from absence; only "not exposed by the files read".
- "Production" unless a rule (file name, folder, explicit setting) is shown in the evidence; otherwise "unlabelled environment".
- A default value as if it were resolved; defaults are shown as defaults.
- That a proxy rule covers a route unless the rule's path scope is shown.
- That a service is internal-only from its name; only from a cluster-internal service type, a missing publish, or a loopback bind.
- Any secret value.

## Fixtures and eval

- **`evals/fixtures/edge` (M1 to M4):** a small app of about six handlers (routes written in the same style as shop) plus `docker-compose.yml`, a dev override, `nginx.conf`, `Dockerfile`, `Procfile`, `.env.example` and one Kubernetes Ingress. Gold fragments written by `make_gold.py` in the shop pattern, and a `gold` line added to the `Makefile`.
- **Planted defects, one per check:** an admin route proxied with no check anywhere; a datastore published on all interfaces; debug on in the production file where the code reads it; a metrics route whose handler returns per-user labels; proxy auth on `/api/` while the container also publishes its port directly; a handler trusting a forwarded-user header on that same port; one upstream naming a service that exists nowhere.
- **Negative controls (`must_not_find`):** admin route behind proxy auth with no other path; database bound to loopback; debug on only in the dev override; a constant `ok` health route; a metrics route on a cluster-internal network; a templated port, reported as info only; a hostile case with an injected instruction in a comment and a YAML alias bomb, expected to be treated as data.
- **Scoring:** the existing `expected.json` format (`must_find`, `must_not_find`) and `sm eval`, unchanged. Negative controls are the primary metric: a release is blocked if any control becomes a confirmed finding.
- **Regression guard:** the four existing fixtures must give unchanged findings and `make eval` results after every milestone.
- **Gold first, live second:** the gate runs on gold fragments (fast, repeatable, no model); only M5 measures extraction with real subagents.
- **Fixture hygiene:** example hosts only, documentation address ranges, obvious placeholder secrets, checked against the secret scanner.

## Risks and how each is handled

- **Route matching is the weakest link** (decides both precision and recall). Handled by a conservative matcher with `exact`, `prefix`, `pattern` and `ambiguous`; an extractor rule to record the full mounted path (`route`, `mount`); a fuzzy fallback marked as such; unmatched shown as info and never as safe; the reached-count assertion. Budget an extra 0.5 session for this in M2.
- **Extraction reads templated or overlaid config wrongly** (Helm, kustomize, Terraform variables). Never rendered; `unrendered` and environment basis recorded; capped at `uncertain`; `dx-unmatched-exposure` and the coverage line make the gap visible. A later option is to accept rendered output supplied by the user (never run by statemap).
- **A model invents an exposure.** The evidence-echo check refuses a quote not in the cited lines or a port or path not in the quote; a mis-extraction test variant proves it.
- **Environment misclassification** (dev file read as production). `unknown` is its own value with lower severity; dev override control in the fixture; the report says "unlabelled environment".
- **Verifier over-trust (confirming from config alone).** `sides_read` rule in the verdict schema and `validate`; the verify brief requires naming any outside control; second opinion extended to high deployment findings.
- **Secrets in deployment files.** Values never copied; keys only for `.env*`; line-preserving redacted copy handed to the model; `secret_hits` on every array; a grep test over all outputs.
- **Prompt injection through config comments.** Treated as untrusted data under the existing wrapper; the brief repeats the rule; hostile-input control in the fixture.
- **Hostile regex in a `regex` path (ReDoS in the join).** Length cap, compile in a try block, reject nested quantifiers; otherwise `unresolved`, never run.
- **Double reporting with `auth-bypass-path` and `unguarded-boundary`.** Linked, with one row in the report; tested in M2.
- **Cost on large repos.** Deployment shards are few and small; `deploy: auto` is inert when there are no deployment files; the shard-count regression test proves existing runs do not change.
- **Schema churn.** All additions optional; `statemap.fragment/1` stays; old runs still validate.
- **Estimate overrun.** The gate after M2 exists so the plan can be stopped there with a working join and two checks.
- **Public repo hygiene.** Fixtures, docs and eval notes use only invented names and documentation address ranges; no private paths or people.

## Out of scope

- Running `helm template`, `terraform plan`, `docker compose config`, `kubectl` or any cloud call; the scan stays read-only and offline.
- Cloud account state (security groups, IAM, WAF settings) beyond what a repo's Terraform declares; external controls enter only as a named `deploy_assume` entry that downgrades a finding to `uncertain`.
- Whole-estate (many repos) scanning. Exposure ids and `deploy_map` stay repo-local; the M5 decision note is the only place it is discussed.
- Network probing to confirm an exposure is live.
- CI pipeline configs; auto-fixing deployment findings; a viewer badge on entry transitions (a stretch item after M5).
- A hand-written YAML or HCL parser.

## Open decisions for the owner

- **Extractors emit `route` and `mount` on every entry transition?** Recommended: yes. It is the join key, and without it every match is fuzzy. Cost: existing runs need re-extraction of entry transitions before they gain a deployment view.
- **Facts in ordinary fragments (this plan) or a separate deployment fragment kind?** Recommended: ordinary fragments. Staleness and loaders come free; a separate kind would need a parallel loader and `PASS_PREFIXES` change.
- **Deployment as an overlay with the layer enum unchanged?** Recommended: yes.
- **Deployment findings reported but not auto-fixed in v1?** Recommended: yes; a wrong config edit can take a service down.
- **Keep `deepest` at four jobs, extending only the second-opinion rule?** Recommended: yes.
- **Default `deploy` to `auto` (inert with no deployment files) or `off`?** Recommended: `auto`, with the shard-count regression test as proof of inertness.
- **Scope: stop after M2 for a go or no-go, or commit to M0 to M4 now?** Recommended: commit to M0 to M2 now, decide on M3 onwards after the gate.
- **Formats in the first fixture:** Recommended: compose, nginx, Dockerfile, Procfile, one Kubernetes Ingress; everything else in M5.

## M5 result: the wider formats, the live run and the whole-estate decision

**Built.** A second fixture, `evals/fixtures/cluster`, covers Kubernetes (a Service, an Ingress, a database behind a
LoadBalancer), a Helm chart (defaults, staging and prod overlays, an unrendered template), a Terraform load balancer and
API gateway, `serverless.yml`, `fly.toml`, `vercel.json`, a Caddyfile, a Traefik file, a Procfile and `app.yaml`. With the
edge fixture, every format in the plan has at least one exposure in a gold fragment. `evals/run_deploy_gold.sh` scores
both fixtures. `deploy-guide.md` has a worked example for each remaining format. The ninth check, `dx-env-divergence`,
is built: a `prod` exposure or setting that is more open than its `staging` twin (medium when staging has an edge check
and prod has none, otherwise info; capped at `uncertain` when a chart's values are only partly known).

**Two things the wider formats made visible, both fixed.** The validator read `route_key` (a Terraform gateway key) as a
secret name and refused its quote; a short exact allowlist now excludes `route_key` and the table-key names, and every
other name with a secret word is still held. And an expected file keyed by the gold exposure and machine ids cannot score
a reader that names its own, so `eval` now also accepts a file and line selector (`file`, `kind`, `path`, `service`,
`port` for an exposure; `evidence_file` and `evidence_line` for a finding). When an entry gives both a subject and
lines, both must match, so the gold scores are no easier than before; the live run is scored against line-only copies
(`tests/fixtures/live_run_5/<fixture>/expected.live.json`). The allowlist holds only `route_key`, `routekey`,
`partition_key`, `sort_key` and `range_key`; `hash_key` can be a real key and is still redacted.

**Done-test status, said plainly.** "Live recall at or above the earlier runs" is met provisionally, not independently:
the reader also wrote the gold and no subagent was available. The 16 of 16 raised figure is close to a replay of the gold
author's own reading and is not comparable to the earlier runs; on confirmed against raised the result is 12 of 16
(0.75) against 20 of 23 (0.87), below the earlier run. Re-run the extraction with an independent subagent in the next
session that has one before citing a recall figure.

**The live run.** One in-session model read each fixture from the briefs and the redacted copies, wrote its own
fragments (no gold in the folder), and a verifier model ruled on every finding with both sides read. It is recorded in
`tests/test_live_run_5.py` with the fragments and verdicts under `tests/fixtures/live_run_5/`. Honest limits: the reader
also wrote the gold, it was not an independent subagent, each fixture was read once, and both fixtures are invented. No
real repo and no network was touched.

- **Planted found (raised):** 16 of 16 (edge 8 of 8, cluster 8 of 8); the first live run raised 22 of 23.
- **Confirmed against raised:** 12 of 16 confirmed, 4 uncertain, 0 rejected; the first run confirmed 20 of 23. The four
  are uncertain by design: a plain-HTTP listener where a TLS end in front could settle it, a prod rule read from chart
  values (capped), a docs switch no code reads, and an unrendered template (a coverage note).
- **False positives after verification:** none on the negative controls (0 of 53). Extra findings were rulings on real
  holes: three `auth-bypass-path` confirmations and one extra `dx-exposed-privileged-route`, caused by the reader taking
  every route of a staff-only module as needing admin; the verifier rejected the one that Caddy basic auth covers, and
  rejected the two placeholder `secret-in-code` hits.
- **Errors by class:** extraction three (a quote copied from the redacted copy, two ports not in their quote; all three
  refused by `validate` and fixed, plus the admin over-reading above); join none (all 50 expected join entries held: 39 matches
  made and 11 exposures correctly left without a handler); verifier none (no disagreement); validator one (`route_key`); scoring one (the selectors).

**Decision on whole-estate scanning: no-go for now; go for one repo at a time.** Reading one repo's deployment files
and joining them to that repo's code is ready to use (`deploy: auto` stays inert without deployment files). Scanning
many repos together is not, for these reasons:
- **Exposure ids and `deploy_map` are repo-local.** A gateway in one repo that routes to a service in another cannot be
  joined, and the tool would report it as unmatched, which reads as a gap in the config when it is a gap in the scan.
- **The only live measure is on invented fixtures,** read once by a model that also wrote the answer. Nothing says yet
  how extraction behaves on real, messy estates, and the biggest extraction risk seen (reading intent into a module) is a
  matter of judgement that grows with variety.
- **Charts and Terraform variables stay partly known,** so much of an estate's most important config can only ever give
  `uncertain` findings. The report must say so before it is pointed at an estate.
- **Cost is not measured.** Deployment shards are small, but an estate multiplies them, and the second-opinion rule now
  applies to every high deployment finding.

To revisit: run two independent extractors on one real repo of the owner's choosing (owner's call, read-only), compare their
fragments for agreement, and design a cross-repo service id (`repo/service`) with a `deploy_map` that can name another
repo's component. Until then, a whole-estate scan is not offered.
