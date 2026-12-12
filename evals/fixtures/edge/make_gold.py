#!/usr/bin/env python3
"""Write the gold fragments for the edge fixture: what a perfect extraction would produce.

The edge fixture is a small web app (six routes) and the deployment files that publish it: two compose files, an
nginx config, a Dockerfile, a Procfile, an env example and one Kubernetes Ingress. Code fragments carry the route
and operations fields the deployment join matches on; deployment fragments carry exposures, services and settings,
each with the config text it was copied from.

The fragments are authored here as data so their sha256 values can be refreshed when the fixture changes. Run it
after editing anything under repo/; the tests fail on stale hashes. Hosts are example.com; nothing here is real.
"""

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "skill" / "statemap" / "scripts"))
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


RT = "portal/routes.py"
BO = "backoffice/routes.py"
SRV = "portal/server.py"
PROD = "docker-compose.prod.yml"
DEV = "docker-compose.dev.yml"
NGX = "deploy/nginx.prod.conf"
DKR = "Dockerfile"
PRC = "Procfile"
ENV = ".env.example"
ING = "k8s/ingress.yaml"
P_BASIS = "file name docker-compose.prod.yml"
D_BASIS = "file name docker-compose.dev.yml"
N_BASIS = "file name nginx.prod.conf"


def handler(name, event, ev_def, ev_ret, file=RT, prefix="portal.routes", **entry):
    """A one-function machine: the route is received, then answered."""
    return {
        "id": f"{prefix}:{name}", "layer": "code", "kind": "function", "initial": ["received"],
        "states": [S("received", "initial", E(file, ev_def)), S("answered", "terminal", E(file, ev_ret))],
        "transitions": [T(f"{name}_request", "received", "answered", event, E(file, ev_def, ev_ret), channel="http", entry=True,
                          **entry)],
    }


def route(path, method="GET"):
    return {"method": method, "path": path}


FRAGMENTS = {
    RT: {
        "component": "portal",
        "machines": [
            handler("list_orders", "GET /api/orders", 6, 9, auth=["user"], route=route("/api/orders")),
            handler("healthz", "GET /healthz", 12, 14, route=route("/healthz"), ops_endpoint="health", data_exposed=["none"]),
            handler("metrics", "GET /metrics", 17, 19, route=route("/metrics"), ops_endpoint="metrics",
                    data_exposed=["metrics-labels"]),
            handler("whoami", "GET /api/whoami", 22, 24, route=route("/api/whoami"), trusts_forwarded_identity=True),
        ],
    },
    BO: {
        "component": "backoffice",
        "machines": [
            {
                "id": "backoffice.routes:admin", "layer": "security", "kind": "other", "long_lived": True,
                "initial": ["outside"],
                "states": [S("outside", "initial"), S("exporting", "normal", E(BO, 8), requires="admin"),
                           S("auditing", "normal", E(BO, 14), requires="admin"),
                           S("reporting", "normal", E(BO, 19), requires="admin")],
                "transitions": [
                    T("export", "outside", "exporting", "GET /admin/export", E(BO, 6, 8), channel="http", entry=True,
                      route=route("/admin/export")),
                    T("export_done", "exporting", "outside", "respond", E(BO, 8)),
                    T("audit", "outside", "auditing", "GET /admin/audit", E(BO, 11, 14), channel="http", entry=True,
                      auth=["admin"], route=route("/admin/audit")),
                    T("audit_done", "auditing", "outside", "respond", E(BO, 14)),
                    T("report", "outside", "reporting", "GET /staff/reports", E(BO, 17, 19), channel="http", entry=True,
                      route=route("/staff/reports")),
                    T("report_done", "reporting", "outside", "respond", E(BO, 19)),
                ],
            },
            # An operations route that nothing outside the cluster is shown to reach, and a handler that takes the
            # caller's name from a header, reached only through a proxy rule that sets it.
            handler("stats", "GET /internal/stats", 22, 24, file=BO, prefix="backoffice.routes", route=route("/internal/stats"),
                    ops_endpoint="metrics", data_exposed=["metrics-labels"]),
            handler("staff_me", "GET /staff/me", 27, 29, file=BO, prefix="backoffice.routes", route=route("/staff/me"),
                    trusts_forwarded_identity=True),
        ],
    },
    SRV: {
        "component": "portal",
        "machines": [],
        "skipped": "no states of its own",
        "config_reads": [{"key": "APP_DEBUG", "evidence": [E(SRV, 4)]}],
    },
    PROD: {
        "component": "root",
        "machines": [],
        "deploy_services": [
            {"name": "web", "ports": [8000], "env_refs": ["APP_DEBUG", "DB_PASSWORD"], "component_hint": "portal",
             "evidence": [E(PROD, 2, 8)]},
            {"name": "proxy", "image": "nginx:1.27", "ports": [80], "evidence": [E(PROD, 9, 14)]},
            {"name": "db", "image": "postgres:16", "ports": [5432], "evidence": [E(PROD, 15, 18)]},
            {"name": "backoffice", "ports": [9100], "component_hint": "backoffice", "evidence": [E(PROD, 19, 22)]},
        ],
        "deploy_settings": [
            {"key": "APP_DEBUG", "kind": "debug", "value_class": "on", "env": "prod", "applies_to": "web",
             "quote": 'APP_DEBUG: "1"', "evidence": [E(PROD, 5)]},
        ],
        "exposures": [
            X(PROD, "prod-web-8000", "port", "compose", "prod", P_BASIS, E(PROD, 8), '- "8000:8000"', published=True,
              listen={"port": 8000, "bind": ""}, target={"service": "web", "port": 8000}),
            X(PROD, "prod-proxy-80", "port", "compose", "prod", P_BASIS, E(PROD, 12), '- "80:80"', published=True,
              listen={"port": 80, "bind": ""}, target={"service": "proxy", "port": 80}),
            X(PROD, "prod-db-5432", "port", "compose", "prod", P_BASIS, E(PROD, 18), '- "5432:5432"', published=True,
              listen={"port": 5432, "bind": ""}, target={"service": "db", "port": 5432}),
            X(PROD, "prod-backoffice-9100", "port", "compose", "prod", P_BASIS, E(PROD, 21, 22), 'expose: - "9100"',
              published=False, listen={"port": 9100, "bind": ""}, target={"service": "backoffice", "port": 9100}),
        ],
    },
    DEV: {
        "component": "root",
        "machines": [],
        "deploy_settings": [
            {"key": "APP_DEBUG", "kind": "debug", "value_class": "on", "env": "dev", "applies_to": "web",
             "quote": 'APP_DEBUG: "1"', "evidence": [E(DEV, 4)]},
        ],
        "exposures": [
            X(DEV, "dev-web-8000", "port", "compose", "dev", D_BASIS, E(DEV, 6), '- "127.0.0.1:8000:8000"', published=True,
              listen={"port": 8000, "bind": "127.0.0.1"}, target={"service": "web", "port": 8000}),
            X(DEV, "dev-db-5432", "port", "compose", "dev", D_BASIS, E(DEV, 9), '- "127.0.0.1:5432:5432"', published=True,
              listen={"port": 5432, "bind": "127.0.0.1"}, target={"service": "db", "port": 5432}),
        ],
    },
    NGX: {
        "component": "deploy",
        "machines": [],
        "exposures": [
            X(NGX, "ngx-listen-80", "listener", "nginx", "prod", N_BASIS, E(NGX, 2), "listen 80;", published=True,
              host="portal.example.com", listen={"port": 80, "protocol": "http", "tls": False}),
            X(NGX, "ngx-api", "route", "nginx", "prod", N_BASIS, E(NGX, 5, 8),
              'location /api/ { auth_basic "api"; auth_basic_user_file /etc/nginx/htpasswd; proxy_pass http://web:8000;',
              host="portal.example.com", path="/api/", match="prefix", target={"service": "web", "port": 8000},
              via=["ngx-listen-80"], edge_auth={"kind": "basic", "name": "api", "applies_to": "/api/"}),
            X(NGX, "ngx-admin", "route", "nginx", "prod", N_BASIS, E(NGX, 11, 12),
              "location /admin/ { proxy_pass http://backoffice:9100;", host="portal.example.com", path="/admin/",
              match="prefix", target={"service": "backoffice", "port": 9100}, via=["ngx-listen-80"]),
            X(NGX, "ngx-staff", "route", "nginx", "prod", N_BASIS, E(NGX, 15, 18),
              'location /staff/ { auth_basic "staff"; auth_basic_user_file /etc/nginx/htpasswd; '
              "proxy_pass http://backoffice:9100;",
              host="portal.example.com", path="/staff/", match="prefix", target={"service": "backoffice", "port": 9100},
              via=["ngx-listen-80"], edge_auth={"kind": "basic", "name": "staff", "applies_to": "/staff/"}),
            X(NGX, "ngx-healthz", "route", "nginx", "prod", N_BASIS, E(NGX, 21, 22),
              "location = /healthz { proxy_pass http://web:8000;", host="portal.example.com", path="/healthz", match="exact",
              target={"service": "web", "port": 8000}, via=["ngx-listen-80"]),
            X(NGX, "ngx-metrics", "route", "nginx", "prod", N_BASIS, E(NGX, 25, 26),
              "location /metrics { proxy_pass http://web:8000;", host="portal.example.com", path="/metrics", match="prefix",
              target={"service": "web", "port": 8000}, via=["ngx-listen-80"]),
            X(NGX, "ngx-legacy", "route", "nginx", "prod", N_BASIS, E(NGX, 29, 30),
              "location /legacy/ { proxy_pass http://billing:9000;", host="portal.example.com", path="/legacy/",
              match="prefix", target={"service": "billing", "port": 9000}, via=["ngx-listen-80"]),
            X(NGX, "ngx-staff-me", "route", "nginx", "prod", N_BASIS, E(NGX, 33, 37),
              'location /staff/me { auth_basic "staff"; auth_basic_user_file /etc/nginx/htpasswd; '
              "proxy_set_header X-Forwarded-User $remote_user; proxy_pass http://backoffice:9100;",
              host="portal.example.com", path="/staff/me", match="prefix", target={"service": "backoffice", "port": 9100},
              via=["ngx-listen-80"], edge_auth={"kind": "basic", "name": "staff", "applies_to": "/staff/me"},
              header_policy={"sets": ["X-Forwarded-User"]}),
            X(NGX, "ngx-listen-8080", "listener", "nginx", "prod", N_BASIS, E(NGX, 42, 44),
              "listen 8080; server_name old.example.com; return 301 https://portal.example.com$request_uri;", published=True,
              host="old.example.com", listen={"port": 8080, "protocol": "http", "tls": False, "redirect_to_tls": True}),
        ],
    },
    DKR: {
        "component": "root",
        "machines": [],
        "exposures": [
            X(DKR, "dockerfile-expose-8000", "port", "dockerfile", "unknown", "none", E(DKR, 4), "EXPOSE 8000",
              published=False, listen={"port": 8000, "protocol": "tcp"}),
        ],
    },
    PRC: {
        "component": "root",
        "machines": [],
        "exposures": [
            X(PRC, "procfile-web", "listener", "procfile", "unknown", "none", E(PRC, 1),
              "web: gunicorn -b 0.0.0.0:$PORT portal.server:app", resolution="partial", published=True,
              listen={"bind": "0.0.0.0"}, target={"service": "web"}),
        ],
    },
    ENV: {
        "component": "root",
        "machines": [],
        "deploy_settings": [
            {"key": "APP_DEBUG", "kind": "debug", "value_class": "off", "env": "unknown", "quote": "APP_DEBUG=0",
             "evidence": [E(ENV, 2)]},
        ],
        "secrets_seen": [{"kind": "password", "evidence": [E(ENV, 3)]}, {"kind": "signing key", "evidence": [E(ENV, 4)]}],
    },
    ING: {
        "component": "k8s",
        "machines": [],
        "exposures": [
            X(ING, "ing-api", "route", "kubernetes", "unknown", "none", [E(ING, 12, 18), E(ING, 6)],
              "- path: /api pathType: Prefix backend: service: name: web port: number: 8000",
              host="portal.example.com", path="/api", match="prefix", target={"service": "web", "port": 8000},
              edge_auth={"kind": "forward-auth", "name": "https://auth.example.com/check", "applies_to": "/api"}),
            X(ING, "ing-reports", "route", "kubernetes", "unknown", "none", E(ING, 19, 25),
              "- path: /reports pathType: Prefix backend: service: name: web port: number: {{ .Values.reportsPort }}",
              resolution="unrendered", host="portal.example.com", path="/reports", match="prefix",
              target={"service": "web", "port": "{{ .Values.reportsPort }}"}),
        ],
    },
}

LANGS = {".py": "python", ".yml": "compose", ".yaml": "kubernetes", ".conf": "nginx"}


def language_of(rel):
    name = Path(rel).name
    return {"Dockerfile": "dockerfile", "Procfile": "procfile", ".env.example": "env"}.get(name) or LANGS.get(Path(rel).suffix, "text")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.json"):
        old.unlink()
    wanted = set(FRAGMENTS) | {"portal/__init__.py", "portal/server.py", "portal/db.py", "backoffice/__init__.py"}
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
