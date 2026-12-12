"""The `dx-` checks: what the deployment files publish, read against the code model.

These read `model["exposure_join"]`, which `build` derives (deploy.join). They run only when the join was
assessed, so a repo with no deployment files gets no findings from here and the report says "deployment not
assessed" instead of passing it. Edge auth is credited only here, never in `auth-bypass-path` or
`unguarded-boundary`: it never raises a move's proven rank in the code model.

Severity comes from deploy.DEPLOY_CHECKS. It applies only when the environment is `prod` or `unknown` (one
step lower for `unknown`); a `dev`, `test` or `staging` exposure raises nothing. A fact that is `partial` or
`unrendered`, a match that is ambiguous, or a control the config says is assumed outside the repo caps the
finding at `uncertain` (field `max_status`): it can be raised for a person to read, never confirmed. The
cap is enforced where a verdict is applied (`statemap verdicts`): a `confirmed` ruling becomes `uncertain`.
The catalogue with examples lives in references/deploy-guide.md and references/checks.md.
"""

from __future__ import annotations

from typing import Any, Iterator

from . import deploy
from .checks import Finding, check, finding
from .util import SEVERITY_ORDER

RAISING_ENVS = ("prod", "unknown")


def _assessed(model: dict[str, Any]) -> dict[str, Any] | None:
    j = model.get("exposure_join")
    return j if isinstance(j, dict) and j.get("assessed") else None


def lower(severity: str, steps: int) -> str:
    """The severity `steps` places down the scale, never below info."""
    return SEVERITY_ORDER[min(SEVERITY_ORDER.index(severity) + steps, len(SEVERITY_ORDER) - 1)]


def gate(severity: str, rec: dict[str, Any]) -> str | None:
    """The severity this exposure's environment allows, or None when it raises nothing."""
    if rec["env"] not in RAISING_ENVS:
        return None
    return lower(severity, 1 if rec["env"] == "unknown" else 0)


def _config_ev(rec: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(e, side="config") for e in rec["evidence"][:2]]


def _code_ev(h: dict[str, Any]) -> list[dict[str, Any]]:
    return [dict(e, side="code") for e in (h.get("evidence") or [])[:2]]


def _where(rec: dict[str, Any]) -> str:
    what = f"route `{rec['path']}`" if rec.get("path") else f"{rec['kind']} `{rec['id']}`"
    return f"{what} in `{rec['file']}`"


def _env_words(rec: dict[str, Any]) -> str:
    return (f"environment `{rec['env']}`, by {rec['env_basis']}" if rec["env"] != "unknown"
            else "an unlabelled environment")


def _cap(f: Finding, why: list[str]) -> Finding:
    if why:
        f["max_status"] = "uncertain"
        f["message"] += " It can only be rated uncertain: " + "; ".join(why) + "."
    return f


@check("dx-exposed-privileged-route", "deployment")
def _exposed_privileged(model: dict[str, Any]) -> Iterator[Finding]:
    j = _assessed(model)
    if not j:
        return
    recs = {r["id"]: r for r in j["exposures"]}
    layers = {m["id"]: m["layer"] for m in model["machines"]}
    base = deploy.DEPLOY_CHECKS["dx-exposed-privileged-route"][0]
    for h in j["handlers"]:
        privileged = h["requires_rank"] > 0
        if not privileged and not h["crosses_boundary"]:
            continue
        # The code's own check is enough when it proves at least what the handler needs.
        if h["code_rank"] >= (h["requires_rank"] if privileged else 1):
            continue
        open_ways = []
        for ex in h["exposed_by"]:
            rec = recs[ex["exposure"]]
            match = next(m for m in rec["matches"] if m["handler"] == h["key"])
            sev = gate(base if privileged else lower(base, 1), rec)
            if rec["scope"] not in ("public", "unknown") or match["edge_auth"] or sev is None:
                continue
            open_ways.append((sev, rec, match))
        if not open_ways:
            continue
        open_ways.sort(key=lambda w: (SEVERITY_ORDER.index(w[0]), w[1]["id"]))
        sev = open_ways[0][0]
        ways = "; ".join(f"{_where(r)}, {_env_words(r)}" for _, r, _m in open_ways[:3])
        needs = f"needs `{h['requires']}`" if privileged else "crosses a trust boundary"
        why = []
        if all(r["resolution"] in deploy.CAPPED_RESOLUTIONS for _, r, _m in open_ways):
            why.append("every way in is read from a value that is " + "/".join(sorted({r["resolution"] for _, r, _m in open_ways})))
        if all(r["scope"] == "unknown" for _, r, _m in open_ways):
            why.append("the files do not say whether any way in is published")
        if any(sk.get("unshown") for _, _r, m in open_ways for sk in m["edge_auth_skipped"]):
            why.append("a check at the edge exists but the file does not show which paths it covers")
        if all(m["quality"] == "ambiguous" for _, _r, m in open_ways):
            why.append("which handler the rule reaches is ambiguous")
        if j.get("assume"):
            why.append("the config names controls outside the repo (" + ", ".join(j["assume"]) + ")")
        extra = " The match is by the route written in the event name, not by a declared route." if h["fuzzy"] else ""
        f = finding(
            "dx-exposed-privileged-route", "deployment", sev,
            f"`{h['route']}` {needs} but nothing checks who calls it: no check in the code, none at the edge. "
            + ("It is published by this config on a public-facing mechanism and not blocked by anything in the repo: "
               if any(r["scope"] == "public" for _, r, _m in open_ways) else
               "The config does not say whether it is published, and nothing in the repo blocks it: ")
            + f"{ways}.{extra}",
            machine=h["machine"], subject=h["route"], layer=layers.get(h["machine"]),
            evidence=_code_ev(h) + [e for _, r, _m in open_ways[:3] for e in _config_ev(r)],
            suggestion="Add an authentication check to the handler, or an auth rule on this route in the config, "
                       "or stop publishing the route.")
        yield _cap(f, why)


@check("dx-unmatched-exposure", "deployment")
def _unmatched_exposure(model: dict[str, Any]) -> Iterator[Finding]:
    j = _assessed(model)
    if not j:
        return
    base = deploy.DEPLOY_CHECKS["dx-unmatched-exposure"][0]
    for rec in j["exposures"]:
        if rec["kind"] != "route" or rec["matches"]:
            continue
        reason = rec["unresolved_reason"] or "no handler was matched"
        f = finding(
            "dx-unmatched-exposure", "deployment", base,
            f"{_where(rec).capitalize()} reaches no handler in the code model: {reason}. This is a coverage note: "
            "either the extractor missed the route, or the config is stale or names something that does not exist.",
            subject=rec["id"], layer="architecture", evidence=_config_ev(rec),
            suggestion="Check the route exists. If it does, extract it again with its full path in `route`; "
                       "if it does not, remove the rule.")
        if rec["resolution"] in deploy.CAPPED_RESOLUTIONS:
            f["message"] += f" The rule is read from a value that is {rec['resolution']}."
        yield f
