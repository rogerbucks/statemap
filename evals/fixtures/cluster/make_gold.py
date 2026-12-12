#!/usr/bin/env python3
"""Write the gold fragments for the cluster fixture: what a perfect extraction would produce.

The cluster fixture is a small ledger service (two routes) and an admin service (four routes), published through the
formats the edge fixture leaves out: Kubernetes (a Service and an Ingress), a Helm chart (defaults, a staging
overlay, a production overlay and an unrendered template), a Terraform load balancer and gateway, serverless.yml,
fly.toml, vercel.json, a Caddyfile, a Traefik file, a Procfile and app.yaml. Code fragments carry the route and
operations fields the deployment join matches on; deployment fragments carry exposures, services and settings, each
with the config text it was copied from.

The fragments are authored here as data so their sha256 values can be refreshed when the fixture changes. Run it
after editing anything under repo/; the tests fail on stale hashes. Hosts are example.com; nothing here is real.
"""

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "skill" / "statemap" / "scripts"))
from smlib.inventory import deploy_kind_by_content, deploy_kind_by_name  # noqa: E402
from smlib.util import fragment_name  # noqa: E402  (the name a fragment must have, whatever the path)

REPO = HERE / "repo"
OUT = HERE / "gold" / "fragments"


def E(file, line, end=None):
    e = {"file": file, "line": line}
    if end:
        e["end_line"] = end
    return e


def S(sid, kind="normal", ev=None, **kw):
    s = {"id": sid, "kind": kind}
    s.update(kw)
    if ev:
        s["evidence"] = [ev]
    return s


def T(tid, frm, to, event, ev, **kw):
    t = {"id": tid, "from": frm, "to": to, "event": event, "source": "observed", "confidence": "high", "evidence": [ev]}
    t.update(kw)
    return t


def X(file, xid, kind, source_kind, env, basis, ev, quote, resolution="literal", **kw):
    """One exposure, as a perfect reader would copy it."""
    x = {"id": xid, "kind": kind, "source_kind": source_kind, "env": env, "env_basis": basis, "resolution": resolution,
         "quote": quote, "evidence": [ev] if isinstance(ev, dict) else ev, "confidence": "high"}
    x.update(kw)
    return x


LR = "ledger/routes.py"
AR = "admin/routes.py"
LS = "ledger/server.py"
K8S = "k8s/ledger.yaml"
VAL = "charts/ledger/values.yaml"
VST = "charts/ledger/values-staging.yaml"
VPR = "charts/ledger/values-prod.yaml"
TPL = "charts/ledger/templates/ingress.yaml"
TF = "infra/main.tf"
SLS = "serverless.yml"
FLY = "fly.toml"
VCL = "vercel.json"
CDY = "Caddyfile"
TRF = "traefik/traefik.yml"
PRC = "Procfile"
GAE = "app.yaml"
STG = "file name values-staging.yaml"
PRD = "file name values-prod.yaml"


def handler(name, event, ev_def, ev_ret, file, prefix, **entry):
    """A one-function machine: the route is received, then answered."""
    return {
        "id": f"{prefix}:{name}", "layer": "code", "kind": "function", "initial": ["received"],
        "states": [S("received", "initial", E(file, ev_def)), S("answered", "terminal", E(file, ev_ret))],
        "transitions": [T(f"{name}_request", "received", "answered", event, E(file, ev_def, ev_ret), channel="http", entry=True,
                          **entry)],
    }


def route(path, method="GET"):
    return {"method": method, "path": path}


def svc(name, ev, **kw):
    return dict({"name": name, "evidence": [ev]}, **kw)


def setting(file, key, kind, value_class, env, quote, line, applies_to="ledger"):
    return {"key": key, "kind": kind, "value_class": value_class, "env": env, "applies_to": applies_to, "quote": quote,
            "evidence": [E(file, line)]}


FRAGMENTS = {
    LR: {
        "component": "ledger",
        "machines": [
            handler("list_entries", "GET /ledger/entries", 5, 8, LR, "ledger.routes", auth=["user"], route=route("/ledger/entries")),
            handler("status", "GET /status", 11, 13, LR, "ledger.routes", route=route("/status"), ops_endpoint="health",
                    data_exposed=["none"]),
        ],
    },
    AR: {
        "component": "admin",
        "machines": [
            {
                "id": "admin.routes:admin", "layer": "security", "kind": "other", "long_lived": True, "initial": ["outside"],
                "states": [S("outside", "initial"), S("exporting", "normal", E(AR, 9), requires="admin"),
                           S("auditing", "normal", E(AR, 15), requires="admin")],
                "transitions": [
                    T("export", "outside", "exporting", "GET /admin/export", E(AR, 7, 9), channel="http", entry=True,
                      route=route("/admin/export")),
                    T("export_done", "exporting", "outside", "respond", E(AR, 9)),
                    T("audit", "outside", "auditing", "GET /admin/audit", E(AR, 12, 15), channel="http", entry=True,
                      auth=["admin"], route=route("/admin/audit")),
                    T("audit_done", "auditing", "outside", "respond", E(AR, 15)),
                ],
            },
            handler("show_vars", "GET /admin/vars", 18, 20, AR, "admin.routes", route=route("/admin/vars"),
                    ops_endpoint="debug", data_exposed=["env"]),
            handler("stats", "GET /admin/stats", 23, 25, AR, "admin.routes", route=route("/admin/stats"),
                    ops_endpoint="metrics", data_exposed=["metrics-labels"]),
        ],
    },
    LS: {
        "component": "ledger",
        "machines": [],
        "skipped": "no states of its own",
        "config_reads": [{"key": "LEDGER_DEBUG", "evidence": [E(LS, 4)]}],
    },
    K8S: {
        "component": "k8s",
        "machines": [],
        "deploy_services": [
            svc("ledger", E(K8S, 1, 11), ports=[8080], component_hint="ledger"),
            svc("ledger-db", E(K8S, 14, 40), image="postgres:16", ports=[5432]),
        ],
        "exposures": [
            X(K8S, "k8s-ledger-svc", "port", "kubernetes", "unknown", "none", E(K8S, 6, 11),
              "type: ClusterIP selector: app: ledger ports: - port: 8080 targetPort: 8080", service_type="ClusterIP",
              listen={"port": 8080}, target={"service": "ledger", "port": 8080}),
            X(K8S, "k8s-db-5432", "port", "kubernetes", "unknown", "none", E(K8S, 18, 23),
              "type: LoadBalancer selector: app: ledger-db ports: - port: 5432 targetPort: 5432", published=True,
              service_type="LoadBalancer", listen={"port": 5432}, target={"service": "ledger-db", "port": 5432}),
            X(K8S, "k8s-ing-ledger", "route", "kubernetes", "unknown", "none", [E(K8S, 53, 59), E(K8S, 47)],
              "- path: /ledger pathType: Prefix backend: service: name: ledger port: number: 8080",
              host="ledger.example.com", path="/ledger", match="prefix", target={"service": "ledger", "port": 8080},
              edge_auth={"kind": "forward-auth", "name": "https://auth.example.com/check", "applies_to": "/ledger"}),
        ],
    },
    VAL: {
        "component": "charts",
        "machines": [],
        "deploy_settings": [setting(VAL, "LEDGER_DEBUG", "debug", "off", "unknown", 'LEDGER_DEBUG: "false"', 7)],
        "exposures": [
            X(VAL, "helm-default-svc", "port", "helm", "unknown", "none", E(VAL, 3, 5), "service: type: ClusterIP port: 8080",
              service_type="ClusterIP", listen={"port": 8080}, target={"service": "ledger", "port": 8080}),
        ],
    },
    VST: {
        "component": "charts",
        "machines": [],
        "deploy_settings": [setting(VST, "LEDGER_DEBUG", "debug", "on", "staging", 'LEDGER_DEBUG: "true"', 2),
                            setting(VST, "API_DOCS", "expose-docs", "off", "staging", 'API_DOCS: "false"', 3)],
        "exposures": [
            X(VST, "helm-staging-ingress", "route", "helm", "staging", STG, E(VST, 4, 10),
              "ingress: enabled: true host: ledger.staging.example.com path: /ledger annotations: "
              'nginx.ingress.kubernetes.io/whitelist-source-range: "10.0.0.0/8" '
              'nginx.ingress.kubernetes.io/auth-url: "https://auth.example.com/check"',
              resolution="partial", host="ledger.staging.example.com", path="/ledger", match="prefix", cidr=["10.0.0.0/8"],
              target={"service": "ledger"},
              edge_auth={"kind": "forward-auth", "name": "https://auth.example.com/check", "applies_to": "/ledger"}),
        ],
    },
    VPR: {
        "component": "charts",
        "machines": [],
        "deploy_settings": [setting(VPR, "LEDGER_DEBUG", "debug", "on", "prod", 'LEDGER_DEBUG: "true"', 2),
                            setting(VPR, "API_DOCS", "expose-docs", "on", "prod", 'API_DOCS: "true"', 3)],
        "exposures": [
            X(VPR, "helm-prod-ingress", "route", "helm", "prod", PRD, E(VPR, 4, 7),
              "ingress: enabled: true host: ledger.example.com path: /ledger", resolution="partial",
              host="ledger.example.com", path="/ledger", match="prefix", target={"service": "ledger"}),
        ],
    },
    TPL: {
        "component": "charts",
        "machines": [],
        "exposures": [
            X(TPL, "tpl-reports", "route", "kubernetes", "unknown", "none", E(TPL, 11, 17),
              "- path: {{ .Values.ingress.reportsPath }} pathType: Prefix backend: service: name: ledger port: number: 8080",
              resolution="unrendered", path="{{ .Values.ingress.reportsPath }}", match="prefix",
              target={"service": "ledger", "port": 8080}),
        ],
    },
    TF: {
        "component": "infra",
        "machines": [],
        "exposures": [
            X(TF, "tf-lb-80", "listener", "terraform", "unknown", "none", E(TF, 6, 9), 'port = 80 protocol = "HTTP"',
              published=True, cidr=["0.0.0.0/0"], listen={"port": 80, "protocol": "http", "tls": False}),
            X(TF, "tf-lb-443", "listener", "terraform", "unknown", "none", E(TF, 17, 20), 'port = 443 protocol = "HTTPS"',
              published=True, cidr=["0.0.0.0/0"], listen={"port": 443, "protocol": "https", "tls": True}),
            X(TF, "tf-gw-export", "route", "terraform", "unknown", "none", E(TF, 26, 27),
              'route_key = "GET /admin/export" authorization_type = "NONE"', path="/admin/export", match="exact",
              methods=["GET"], target={"service": "admin"}, via=["tf-lb-80", "tf-lb-443"]),
            X(TF, "tf-gw-audit", "route", "terraform", "unknown", "none", E(TF, 33, 34),
              'route_key = "GET /admin/audit" authorization_type = "NONE"', path="/admin/audit", match="exact",
              methods=["GET"], target={"service": "admin"}, via=["tf-lb-80", "tf-lb-443"]),
        ],
    },
    SLS: {
        "component": "functions",
        "machines": [],
        "deploy_services": [svc("vars", E(SLS, 6, 11), component_hint="admin"),
                            svc("entries", E(SLS, 12, 19), component_hint="ledger")],
        "exposures": [
            X(SLS, "sls-vars", "route", "platform", "unknown", "none", E(SLS, 7, 11),
              "handler: admin.routes.show_vars events: - httpApi: path: /admin/vars method: get", path="/admin/vars",
              match="exact", methods=["GET"], published=True, target={"service": "vars"}),
            X(SLS, "sls-entries", "route", "platform", "unknown", "none", E(SLS, 13, 19),
              "handler: ledger.routes.list_entries events: - httpApi: path: /ledger/entries method: get authorizer: name: userJwt",
              path="/ledger/entries", match="exact", methods=["GET"], published=True, target={"service": "entries"},
              edge_auth={"kind": "jwt", "name": "userJwt", "applies_to": "/ledger/entries"}),
        ],
    },
    FLY: {
        "component": "platform",
        "machines": [],
        "exposures": [
            X(FLY, "fly-http", "listener", "platform", "unknown", "none", E(FLY, 4, 5), "internal_port = 8080 force_https = true",
              published=True, listen={"protocol": "http", "redirect_to_tls": True}, target={"service": "ledger", "port": 8080}),
        ],
    },
    VCL: {
        "component": "platform",
        "machines": [],
        "exposures": [
            X(VCL, "vercel-status", "route", "platform", "unknown", "none", E(VCL, 3),
              '{ "source": "/status", "destination": "https://ledger.example.com/status" }', path="/status", match="exact",
              published=True, target={"service": "ledger"}),
            X(VCL, "vercel-ledger", "route", "platform", "unknown", "none", E(VCL, 4),
              '{ "source": "/ledger/(.*)", "destination": "https://ledger.example.com/ledger/$1" }', path="/ledger/(.*)",
              match="regex", published=True, target={"service": "ledger"}),
        ],
    },
    CDY: {
        "component": "proxy",
        "machines": [],
        "exposures": [
            X(CDY, "caddy-listen", "listener", "caddy", "unknown", "none", E(CDY, 1), "stats.example.com {",
              resolution="resolved", published=True, host="stats.example.com", listen={"port": 443, "protocol": "https", "tls": True}),
            X(CDY, "caddy-stats", "route", "caddy", "unknown", "none", E(CDY, 2, 6), "handle /admin/stats {",
              host="stats.example.com", path="/admin/stats", match="exact", target={"service": "admin"}, via=["caddy-listen"],
              edge_auth={"kind": "basic", "name": "staff", "applies_to": "/admin/stats"}),
        ],
    },
    TRF: {
        "component": "proxy",
        "machines": [],
        "exposures": [
            X(TRF, "tr-websecure", "listener", "traefik", "unknown", "none", E(TRF, 2, 3), 'websecure: address: ":443"',
              published=True, listen={"port": 443, "protocol": "https", "tls": True}),
            X(TRF, "tr-ledger", "route", "traefik", "unknown", "none", [E(TRF, 7, 13), E(TRF, 21, 23)],
              'rule: "PathPrefix(`/ledger`)" entryPoints: - websecure middlewares: - sso service: ledger tls: {}',
              path="/ledger", match="prefix", target={"service": "ledger"}, via=["tr-websecure"],
              edge_auth={"kind": "forward-auth", "name": "https://auth.example.com/check", "applies_to": "/ledger"}),
            X(TRF, "tr-audit", "route", "traefik", "unknown", "none", E(TRF, 15, 19),
              'rule: "Path(`/admin/audit`)" entryPoints: - websecure service: admin tls: {}', path="/admin/audit",
              match="exact", target={"service": "admin"}, via=["tr-websecure"]),
        ],
    },
    PRC: {
        "component": "platform",
        "machines": [],
        "exposures": [
            X(PRC, "procfile-web", "listener", "procfile", "unknown", "none", E(PRC, 1),
              "web: python -m ledger.server --host 0.0.0.0 --port $PORT", resolution="partial", published=True,
              listen={"bind": "0.0.0.0"}, target={"service": "ledger"}),
        ],
    },
    GAE: {
        "component": "platform",
        "machines": [],
        "exposures": [
            X(GAE, "gae-status", "route", "platform", "unknown", "none", E(GAE, 3, 5), "- url: /status script: auto secure: always",
              path="/status", match="regex", published=True, target={"service": "ledger"}),
        ],
    },
}


def language_of(rel):
    kind = deploy_kind_by_name(rel) or deploy_kind_by_content(rel, (REPO / rel).read_text(encoding="utf-8"))
    return kind or {".py": "python"}.get(Path(rel).suffix, "text")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.json"):
        old.unlink()
    wanted = set(FRAGMENTS) | {"ledger/__init__.py", "admin/__init__.py"}
    for rel in sorted(wanted):
        path = REPO / rel
        body = FRAGMENTS.get(rel, {"machines": [], "skipped": "no states of its own"})
        frag = {"schema": "statemap.fragment/1", "file": rel, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "language": language_of(rel), "extractor": "gold (hand-written)"}
        frag.update(body)
        (OUT / fragment_name(rel)).write_text(json.dumps(frag, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(list(OUT.glob('*.json')))} gold fragments to {OUT}")


if __name__ == "__main__":
    main()
