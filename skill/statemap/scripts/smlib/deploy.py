"""Deployment context: the contract (names and tables) the rest of statemap shares.

M0 holds only data: the check ids with their category and base severity, and the words a fragment may use.
The join that matches exposures to handlers, and the checks that use it, come in later milestones and
read these tables, so the docs and the code cannot disagree (a test pins both).
See references/deploy-guide.md and the plan in docs/plans/deployment-context.md.
"""

from __future__ import annotations

CATEGORY = "deployment"

# id -> (base severity, one-line meaning). Severity applies only when the environment is prod or unknown
# (lower for unknown) and the value is literal or resolved; partial or unrendered caps at uncertain.
DEPLOY_CHECKS: dict[str, tuple[str, str]] = {
    "dx-exposed-privileged-route": ("critical", "a public route reaches a handler that needs a privilege, with no check in code or at the edge"),
    "dx-internal-published": ("high", "a component meant to be internal is published to the public"),
    "dx-debug-in-prod": ("high", "a debug or verbose-errors setting in a production file that the code reads"),
    "dx-ops-endpoint-exposed": ("high", "a public route reaches an operations endpoint that gives data away"),
    "dx-edge-auth-bypass": ("critical", "a check at the edge protects one way in, and another way in skips it"),
    "dx-forwarded-identity-spoofable": ("high", "a handler trusts a forwarded identity header that a way in does not set or strip"),
    "dx-tls-off": ("medium", "a public listener serves plain HTTP, or the proxy skips TLS to its upstream"),
    "dx-unmatched-exposure": ("info", "a coverage note: an exposure with no handler, or a handler named by config that does not exist"),
    "dx-env-divergence": ("info", "the same listener or setting is more open in production than in staging"),
}

EXPOSURE_KINDS = ("route", "port", "listener")
SCOPES = ("public", "cluster", "host-local", "unknown")
RESOLUTIONS = ("literal", "resolved", "partial", "unrendered")
# A fact in these resolutions can only ever give an uncertain finding.
CAPPED_RESOLUTIONS = ("partial", "unrendered")

# What a deployment report may not claim (references/checks.md, "What a report must never claim").
NEVER_CLAIM = (
    "reachable from the internet",
    "not exposed",
    "safe",
    "production",
)
