"""Check fragments and verdicts: schema, references inside each machine, evidence lines, secrets.

A fragment that fails here is refused by `build`, so a subagent's mistake is caught at
the file it made, not three stages later.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from . import logic
from .jsonschema_lite import validate as schema_validate
from .terms import term_key
from .util import SCHEMA_DIR, read_json, read_json_checked

_SCHEMAS: dict[str, dict] = {}

# Values that look like real secrets. A fragment records where a secret is, never what it is.
SECRET_PATTERNS = [
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@'\"]*:[^/\s@'\"]{3,}@"),
    re.compile(r"(?i)\b(?:AccountKey|SharedAccessKey|SharedAccessSignature)=[A-Za-z0-9+/=]{16,}"),
    re.compile(r"(?i)\b\w*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential|auth)\w*"
               r"\s*[:=]\s*['\"][^'\"\s]{8,}['\"]"),
]

# Fields that hold hashes, not secrets.
_HASH_FIELDS = {"sha256", "covers", "verdict_hashes", "file_hashes"}
_TOKEN = re.compile(r"[A-Za-z0-9+/_=-]{32,}")


def _entropy(s: str) -> float:
    counts = {c: s.count(c) for c in set(s)}
    return -sum(n / len(s) * math.log2(n / len(s)) for n in counts.values())


def high_entropy(s: str) -> str | None:
    """A long token of mixed letters and digits with more randomness than hex can carry."""
    for tok in _TOKEN.findall(s):
        if re.search(r"\d", tok) and re.search(r"[a-z]", tok) and re.search(r"[A-Z]", tok) and _entropy(tok) > 4.3:
            return tok
    return None


PASS_PREFIXES = ("_lift/", "_security/")


def _schema(name: str) -> dict:
    if name not in _SCHEMAS:
        _SCHEMAS[name] = read_json(SCHEMA_DIR / f"{name}.schema.json")
    return _SCHEMAS[name]


def _strings(node: Any):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for k, v in node.items():
            if k not in _HASH_FIELDS:
                yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)


def secret_hits(node: Any) -> list[str]:
    hits = []
    for s in _strings(node):
        for rx in SECRET_PATTERNS:
            if rx.search(s):
                hits.append(rx.pattern[:40])
        if high_entropy(s):
            hits.append("high-entropy token")
    return hits


def _evidence_errors(evs: list[dict], files: dict[str, dict], where: str) -> list[str]:
    errors = []
    for ev in evs or []:
        info = files.get(ev["file"])
        if info is None:
            errors.append(f"{where}: evidence file {ev['file']!r} is not in the inventory")
            continue
        lines = info.get("lines")
        if lines and ev["line"] > lines:
            errors.append(f"{where}: evidence line {ev['line']} is past the end of {ev['file']} ({lines} lines)")
        if ev.get("end_line") and ev["end_line"] < ev["line"]:
            errors.append(f"{where}: end_line before line")
    return errors


def _squash(text: str) -> str:
    """Letters and digits only, lower case, and none of the little words a label adds: `when the build happens` -> `build`."""
    words = re.findall(r"[a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(text)).lower())
    return "".join(w for w in words if w not in {"when", "if", "the", "a", "an", "is", "it", "happens", "has", "been", "after", "then", "to"})


def _restates(label: str, *names: Any) -> bool:
    """True when a plain label only says the code name again (any case, spaces or underscores)."""
    mine = _squash(label)
    return bool(mine) and any(n and _squash(n) == mine for n in names)


def check_fragment(frag: Any, files: dict[str, dict] | None = None, repo: Path | None = None) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) for one fragment. files maps path -> inventory entry.

    REPO, when given, is the reviewed repo's root: a deployment fact is then checked against the file's own text
    (its quote must be in the cited lines), so a made-up exposure is refused."""
    errors = schema_validate(frag, _schema("fragment"))
    if isinstance(frag, dict) and "exposure_join" in frag:
        # The join is derived by `build`; an extractor that writes one is claiming a result it cannot know.
        errors.append("exposure_join is derived by build and is never written in a fragment")
    warnings: list[str] = []
    # A plain label that runs long is a style problem, not a broken fragment: it warns and the fragment is kept.
    warnings.extend(e for e in errors if re.search(r"\.label: is longer than \d+ characters", e))
    errors = [e for e in errors if e not in warnings]
    if errors:
        return errors, warnings
    is_pass = frag["file"].startswith(PASS_PREFIXES)
    if files is not None and not is_pass:
        info = files.get(frag["file"])
        if info is None:
            errors.append(f"file {frag['file']!r} is not in the inventory")
        elif frag.get("sha256") and info.get("sha256") != frag["sha256"]:
            warnings.append("sha256 does not match the inventory: the file changed since extraction (stale)")
        elif not frag.get("sha256"):
            errors.append("sha256 is required for a file fragment")
    if is_pass and files is not None:
        for path, sha in (frag.get("covers") or {}).items():
            info = files.get(path)
            if info is None:
                errors.append(f"covers names {path!r}, which is not in the inventory")
            elif info.get("sha256") != sha:
                warnings.append(f"covers: {path} changed since this pass ran (stale)")
        if not frag.get("covers"):
            warnings.append("pass fragment has no covers: it cannot go stale when its files change")
    if frag.get("skipped") and frag["machines"]:
        warnings.append("marked skipped but has machines")

    seen_ids: set[str] = set()
    for m in frag["machines"]:
        where = f"machine {m['id']}"
        if m["id"] in seen_ids:
            errors.append(f"{where}: duplicate machine id in one fragment")
        seen_ids.add(m["id"])
        states = [s["id"] for s in m["states"]]
        dupes = {s for s in states if states.count(s) > 1}
        if dupes:
            errors.append(f"{where}: duplicate state ids {sorted(dupes)}")
        known = set(states)
        for init in m.get("initial", []):
            if init not in known:
                errors.append(f"{where}: initial state {init!r} is not declared")
        tids: set[str] = set()
        for i, t in enumerate(m["transitions"]):
            tw = f"{where} transition {t.get('id') or i}"
            if t["from"] != "*" and t["from"] not in known:
                errors.append(f"{tw}: from-state {t['from']!r} is not declared in this machine")
            if t["to"] not in known:
                errors.append(f"{tw}: to-state {t['to']!r} is not declared in this machine")
            if t.get("failure_to") and t["failure_to"] not in known:
                errors.append(f"{tw}: failure_to {t['failure_to']!r} is not declared")
            if t.get("id"):
                if t["id"] in tids:
                    errors.append(f"{tw}: duplicate transition id")
                tids.add(t["id"])
            if not t["evidence"] and t["source"] != "inferred":
                errors.append(f"{tw}: declared or observed transitions need evidence")
            if files is not None:
                errors.extend(_evidence_errors(t["evidence"], files, tw))
            if t.get("guard_expr") is not None:
                errors.extend(f"{tw}: {e}" for e in logic.tree_errors(t["guard_expr"]))
            if t.get("label") and _restates(t["label"], t["event"], t.get("guard")):  # a new field: refused
                errors.append(f"{tw}: label {t['label']!r} only repeats the code name; say what it means in plain words")
        for s in m["states"]:
            # A stage's `label` existed before plain labels, so a restating one is not an error (that would make `build` skip
            # the whole fragment): the label is dropped, so the stage is worded from its id and marked auto-worded, and
            # everything else in the fragment is kept.
            if s.get("label") and _restates(s["label"], s["id"]):
                warnings.append(f"{where} state {s['id']}: label {s['label']!r} only repeats the code name, so it is dropped and "
                                "the stage is auto-worded; say what it means in plain words")
                del s["label"]
        unlabelled_s = sum(1 for s in m["states"] if not s.get("label"))
        unlabelled_t = sum(1 for t in m["transitions"] if not t.get("label"))
        if unlabelled_s or unlabelled_t:
            warnings.append(f"{where}: {unlabelled_s} stage(s) and {unlabelled_t} move(s) have no plain `label`; "
                            "the report words them automatically and marks them as auto-worded")
        if files is not None:
            for s in m["states"]:
                errors.extend(_evidence_errors(s.get("evidence", []), files, f"{where} state {s['id']}"))
    names = {n for m in frag["machines"] for t in m["transitions"] for n in logic.term_names(t.get("guard_expr"))}
    for m in frag["machines"]:
        for t in m["transitions"]:
            warnings.extend(f"machine {m['id']} transition {t.get('id')}: {w}" for w in logic.tree_warnings(t.get("guard_expr"), names))
    mids = {m["id"] for m in frag["machines"]}
    for ln in frag.get("label_notes", []):
        if re.split(r"[#@]", ln["target"], maxsplit=1)[0] not in mids:
            warnings.append(f"label_notes target {ln['target']!r} names a machine that is not in this fragment, so the note may never show")
    for a in frag.get("annotations", []):
        if not re.match(r"^[A-Za-z0-9_.:/-]+[#@][A-Za-z0-9_.:>*-]+$", a["target"]):
            errors.append(f"annotation target {a['target']!r} must be machine#transition or machine@state")
            continue
        errors.extend(annotation_errors(a))
    for link in frag.get("links", []):
        for end in (link["from"], link["to"]):
            if not re.match(r"^[A-Za-z0-9_.:/-]+(?:[#@][A-Za-z0-9_.:>*-]+)?$", end):
                errors.append(f"link end {end!r} must be machine, machine#transition or machine@state")
    errors.extend(deploy_fact_errors(frag, files))
    errors.extend(deploy_file_errors(frag, files, repo, is_pass, warnings))
    errors.extend(config_read_errors(frag, files, repo, is_pass))
    if files is not None:
        for sec in frag.get("secrets_seen", []):
            errors.extend(_evidence_errors(sec["evidence"], files, "secrets_seen"))
    hits = secret_hits(frag)
    if hits:
        errors.append(f"fragment contains what looks like a secret value ({hits[0]}...): record its location in secrets_seen, never the value")
    return errors, warnings


HTTP_METHODS = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT")
MAX_REGEX_PATH = 200
_NESTED_QUANTIFIER = re.compile(r"\([^()]*[+*}][^()]*\)\s*(?:[+*{]|\?\?)")
_KV = re.compile(r"""(?<![\w.-])(?:--?)?([A-Za-z_][\w.-]*)["']?\s*[:=]\s*("[^"]*"|'[^']*'|[^\s,}\]]*)""")
_ENV_SPACE = re.compile(r"(?i)^\s*(?:ENV|ARG)\s+([A-Za-z_][\w.-]*)\s+(\S.*)$")
_SECRET_WORDS = {"password", "passwd", "pwd", "passphrase", "secret", "secrets", "token", "key", "apikey", "credential", "credentials"}
_NAME_ENDINGS = {"name", "ref", "file", "path", "env", "from", "enabled", "id", "url"}
# Whole key names that contain a secret word but name a route or a table column, never a credential. The list is
# short and exact on purpose: a name that is not on it is still held as secret-named.
_NOT_SECRET_KEYS = {"route_key", "routekey", "partition_key", "sort_key", "range_key"}
_PLAIN_VALUES = {"", "true", "false", "yes", "no", "on", "off", "none", "null", "~"}


def _key_is_secret_named(key: str) -> bool:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key)
    parts = [p for p in re.split(r"[^A-Za-z0-9]+", spaced.lower()) if p]
    if not parts or parts == ["key"] or "public" in parts or parts[-1] in _NAME_ENDINGS or "_".join(parts) in _NOT_SECRET_KEYS:
        return False
    return any(p in _SECRET_WORDS for p in parts)


def _value_is_placeholder(value: str) -> bool:
    v = value.strip().strip("\"'").strip()
    if v.lower() in _PLAIN_VALUES or v[:1] in ("$", "<", "%") or v.startswith(("{{", "[", "ENV[")):
        return True
    if v.startswith(("/run/secrets/", "/var/run/secrets/", "file://")):
        return True
    # A reference to another variable by name (DB_PASSWORD_FILE): capitals with an underscore.
    return bool(re.fullmatch(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+", v))


def quote_secret_hits(quote: str) -> list[str]:
    """Secret-named keys in a quoted config line whose value is written out (`DB_PASSWORD=...`, `password: ...`).

    The general scan only sees values in quote marks; config lines are usually bare. A value that is a
    placeholder, a `${VAR}` reference, a file path under /run/secrets or the name of another variable passes.
    """
    pairs = [(m.group(1), m.group(2)) for m in _KV.finditer(quote)]
    em = _ENV_SPACE.match(quote)
    if em:
        pairs.append((em.group(1), em.group(2)))
    return [k for k, v in pairs if _key_is_secret_named(k) and not _value_is_placeholder(v)]


def _quote_errors(items: list[dict], where: str) -> list[str]:
    errors = []
    for item in items:
        for k in quote_secret_hits(str(item.get("quote", ""))):
            errors.append(f"{where}: quote holds a value for the secret-named key {k!r}; looks like a secret value, never copy it: "
                          f"quote the line with the value left out ({k}=) or as a ${{VAR}} reference")
    return errors


def _own_file_errors(evs: list[dict], frag: dict[str, Any], where: str) -> list[str]:
    allowed = {frag.get("file")} | set(frag.get("covers") or [])
    return [f"{where}: evidence file {ev['file']!r} is not this fragment's file; name it in `covers` so a change to it marks this stale, "
            "or give the fact to the fragment of that file" for ev in evs or [] if ev["file"] not in allowed]


def _regex_path_errors(path: str, where: str) -> list[str]:
    errors = []
    if len(path) > MAX_REGEX_PATH:
        errors.append(f"{where}: a regex path is longer than {MAX_REGEX_PATH} characters")
    if _NESTED_QUANTIFIER.search(path):
        errors.append(f"{where}: a regex path with a repeat inside a repeat can run for ever on crafted input; "
                      "record it without the nesting, or set match to prefix")
    try:
        re.compile(path)
    except re.error as e:
        errors.append(f"{where}: regex path does not compile ({e})")
    return errors


_HEADER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,63}")


def config_read_errors(frag: dict[str, Any], files: dict[str, dict] | None, repo: Path | None, is_pass: bool) -> list[str]:
    """`config_reads` are a code file's: the keys it reads. They cite their own file, and when the repo is at hand
    the key is held to the lines cited, so a key the reader made up is refused."""
    reads = frag.get("config_reads") or []
    if not reads:
        return []
    if is_pass:
        return ["config_reads belong to a code file's fragment, not a pass fragment"]
    info = (files or {}).get(frag["file"]) if files is not None else None
    if info is not None and info.get("deploy_kind"):
        return [f"config_reads are for code files; {frag['file']} is a deployment file, whose settings go in deploy_settings"]
    errors: list[str] = []
    for r in reads:
        where = f"config read {r['key']}"
        errors.extend(_own_file_errors(r["evidence"], frag, where))
        if files is not None:
            errors.extend(_evidence_errors(r["evidence"], files, where))
    if repo is not None and info is not None and frag.get("sha256") == info.get("sha256") and not errors:
        path = Path(repo) / frag["file"]
        try:
            if path.is_symlink() or not path.is_file():
                return errors
            lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
        except OSError:
            return errors
        for r in reads:
            if not _word_in(_cited(lines, r["evidence"]), r["key"]):
                errors.append(f"config read {r['key']}: the key is not in the cited lines of {frag['file']}; "
                              "cite the line that reads it (a key made up or taken from another place is refused)")
    return errors


def deploy_fact_errors(frag: dict[str, Any], files: dict[str, dict] | None) -> list[str]:
    """Rules the schema cannot say for the deployment arrays and the transition fields beside them."""
    errors: list[str] = []
    for key, name in (("exposures", "id"), ("deploy_services", "name")):
        seen: set[str] = set()
        for item in frag.get(key) or []:
            if item[name] in seen:
                errors.append(f"{key}: duplicate {name} {item[name]!r}")
            seen.add(item[name])
    ids = {e["id"] for e in frag.get("exposures") or []}
    for e in frag.get("exposures") or []:
        where = f"exposure {e['id']}"
        basis = e["env_basis"].strip().lower()
        if e["env"] == "unknown" and basis not in ("none", "no rule"):
            errors.append(f"{where}: env is unknown, so env_basis must say `none`; a rule that placed it would have named an environment")
        if e["env"] != "unknown" and basis in ("", "none", "no rule"):
            errors.append(f"{where}: env {e['env']} needs the rule that decided it (a file name, a folder, a setting) in env_basis")
        target = e.get("target")
        if target is not None and not str(target["service"]).strip():
            errors.append(f"{where}: target.service is empty")
        if e["kind"] == "route" and not ((e.get("path") or "").strip() or (target and str(target["service"]).strip())):
            errors.append(f"{where}: a route needs a path or a target")
        if e.get("match") == "regex":
            if not (e.get("path") or "").strip():
                errors.append(f"{where}: a regex match needs a path")
            else:
                errors.extend(_regex_path_errors(e["path"], where))
        for m in e.get("methods") or []:
            if m != m.upper():
                errors.append(f"{where}: methods must be in capitals, not {m!r}")
        for v in e.get("via") or []:
            if v == e["id"]:
                errors.append(f"{where}: via names the exposure itself")
            elif v not in ids:
                errors.append(f"{where}: via {v!r} is not an exposure in this fragment")
        for side in ("sets", "strips"):
            for h in (e.get("header_policy") or {}).get(side) or []:
                if not _HEADER_NAME.fullmatch(h):
                    errors.append(f"{where}: header_policy.{side} names {h!r}, which is not a header name (letters, digits and hyphens)")
        if (e.get("listen") or {}).get("redirect_to_tls") and (e.get("listen") or {}).get("tls"):
            errors.append(f"{where}: a listener that ends TLS itself and also redirects to https says two things; record the one the file shows")
        errors.extend(_own_file_errors(e["evidence"], frag, where))
        if files is not None:
            errors.extend(_evidence_errors(e["evidence"], files, where))
    errors.extend(_quote_errors(frag.get("exposures") or [], "exposure quote"))
    errors.extend(_quote_errors(frag.get("deploy_settings") or [], "deploy setting quote"))
    for s in frag.get("deploy_services") or []:
        errors.extend(_own_file_errors(s["evidence"], frag, f"deploy service {s['name']}"))
        if files is not None:
            errors.extend(_evidence_errors(s["evidence"], files, f"deploy service {s['name']}"))
    for s in frag.get("deploy_settings") or []:
        errors.extend(_own_file_errors(s["evidence"], frag, f"deploy setting {s['key']}"))
        if files is not None:
            errors.extend(_evidence_errors(s["evidence"], files, f"deploy setting {s['key']}"))
    for m in frag.get("machines") or []:
        for t in m["transitions"]:
            de = t.get("data_exposed")
            if de and "none" in de and len(set(de)) > 1:
                errors.append(f"machine {m['id']} transition {t.get('id')}: data_exposed `none` cannot be listed with anything else")
            r = t.get("route")
            if r and r["method"] != r["method"].upper():
                errors.append(f"machine {m['id']} transition {t.get('id')}: route.method must be in capitals (GET, POST, *)")
            elif r and r["method"] != "*" and r["method"] not in HTTP_METHODS:
                errors.append(f"machine {m['id']} transition {t.get('id')}: route.method {r['method']!r} is not an HTTP method or *")
            if r and not r["path"].startswith("/"):
                errors.append(f"machine {m['id']} transition {t.get('id')}: route.path must start with /")
            if (t.get("ops_endpoint") or t.get("data_exposed") or r or t.get("mount") or t.get("trusts_forwarded_identity")) and not t.get("entry"):
                errors.append(f"machine {m['id']} transition {t.get('id')}: route, mount, ops_endpoint, data_exposed and "
                              "trusts_forwarded_identity belong on an entry transition")
    return errors


# What the inventory calls a deployment file's format, and the `source_kind` words a fact from it may use.
_SOURCE_KINDS: dict[str, tuple[str, ...]] = {
    "compose": ("compose",), "kubernetes": ("kubernetes", "helm"), "helm-values": ("helm", "kubernetes"),
    "nginx": ("nginx",), "caddy": ("caddy",), "traefik": ("traefik",), "terraform": ("terraform",),
    "tfvars": ("terraform",), "dockerfile": ("dockerfile",), "procfile": ("procfile",), "env": ("env",),
    "flyio": ("platform",), "vercel": ("platform",), "appengine": ("platform",), "serverless": ("platform",),
}
# A `.env` file is read for its keys. These keys hold no secret, so their values stay in the redacted copy.
ENV_KEEP_KEYS = {"debug", "flask_debug", "django_debug", "app_debug", "node_env", "app_env", "environment",
                 "flask_env", "rails_env", "log_level", "port"}
REDACTED = "<redacted>"
_FACT_ARRAYS = ("exposures", "deploy_services", "deploy_settings")


_URL_PATTERN = SECRET_PATTERNS[9]
MIN_HIDDEN = 2
# Secret shapes the redacted copy hides on top of SECRET_PATTERNS. Each hides the value only, so the line stays readable.
_URL_USERINFO = re.compile(r"\b[a-z][a-z0-9+.-]*://([^/\s:@'\"<>]*):([^/\s@'\"<>]+)@")
_FLAG_WORDS = {"requirepass", "masterauth", "pass", "auth", "apikey", "authkey", "authtoken"}
_FLAG = re.compile(r"(?<![\w-])--?([A-Za-z][\w-]*)(?:=|[\s,]+[\"']?|[\"'\],\s]+)(\"[^\"]*\"|'[^']*'|[^\s,\"'\]=][^\s,\"'\]]*)")
_FLAG_USER = re.compile(r"(?<![\w-])(?:-u|--user|--proxy-user|--basic-auth)(?:=|\s+)[\"']?([^\s\"']*:[^\s\"']+)")
_FLAG_P_ATTACHED = re.compile(r"(?<![\w-])-p(?=[A-Za-z_])([^\s\"',\]]+)")
_FLAG_P_SPACED = re.compile(r"(?i)\b(?:mysql|mariadb|mysqldump|psql|redis-cli|sshpass|htpasswd)\b[^\n]*?\s-p\s+([^\s\"']+)")
_AUTH_HEADER = re.compile(r"(?i)\bauthorization\b[\"']?\s*[:=,\s]\s*[\"']?(?:(?:basic|bearer|token|digest)\s+)?([^\s\"';,]+)")
_BEARER = re.compile(r"(?i)\b(?:bearer|token)\s+([A-Za-z0-9._~+/=-]{6,})")
_NGINX_HEADER = re.compile(r"""(?i)^\s*(?:proxy_set_header|add_header|fastcgi_param|uwsgi_param)\s+([\w$-]+)\s+("[^"]*"|'[^']*'|[^;\s][^;]*?)\s*;""")
_NGINX_SET = re.compile(r"""^\s*set\s+\$(\w+)\s+("[^"]*"|'[^']*'|[^;\s][^;]*?)\s*;""")
_HASH = re.compile(r"(?:[\w.@-]+:)?\${1,2}(?:apr1|2[aby]?|[156])\${1,2}[^\s'\",]+|(?:[\w.@-]+:)?\{(?:SHA|SSHA)\}[A-Za-z0-9+/=]+")
_BLOCK_START = re.compile(r"^(\s*)(?:-\s+)?([A-Za-z_][\w.-]*)\s*:\s*[|>][+-]?\d?\s*(?:#.*)?$")
_STRUCTURAL = re.compile(r"[/:$.]|^\d+$|^(?:true|false|on|off|yes|no)$", re.I)
_HEADER_SECRET_PARTS = {"authorization", "cookie", "auth", "token", "key", "secret", "password", "passwd", "apikey", "credential"}


def _flag_is_secret(name: str) -> bool:
    parts = [p for p in re.split(r"[^a-z0-9]+", name.lower()) if p]
    if not parts or parts[-1] in _NAME_ENDINGS or "public" in parts:
        return False
    return any(p in _SECRET_WORDS or p in _FLAG_WORDS for p in parts)


def _redact_line(line: str, kind: str | None) -> tuple[str, list[str]]:
    """One config line with every secret-looking value replaced by <redacted>, and the values it hid.

    Only the values hidden because they may be secrets come back: a `.env` value hidden just to keep the copy to
    keys is not a secret, and a quote that happens to contain it (`app`, `0.0.0.0`) is not a leak.
    """
    env_file = kind == "env"
    spans: list[tuple[int, int, bool]] = []

    def hide(a: int, b: int, hard: bool = True) -> None:
        if b > a:
            spans.append((a, b, hard))

    for m in _KV.finditer(line):
        key, value = m.group(1), m.group(2)
        secret_key = _key_is_secret_named(key)
        if env_file:
            keep = not secret_key and (key.lower() in ENV_KEEP_KEYS or _value_is_placeholder(value))
            keep = keep or (secret_key and _value_is_placeholder(value))
            if not keep:
                hide(m.start(2), m.end(2), secret_key)
        elif secret_key and not _value_is_placeholder(value):
            hide(m.start(2), m.end(2))
    em = _ENV_SPACE.match(line)
    if em and _key_is_secret_named(em.group(1)) and not _value_is_placeholder(em.group(2)):
        hide(em.start(2), em.end(2))
    for rx in SECRET_PATTERNS:
        if rx is _URL_PATTERN:
            continue  # hidden by the userinfo rule below, which keeps the scheme and host
        for m in rx.finditer(line):
            hide(m.start(), m.end())
    # scheme://user:password@host: hide the credentials, keep the scheme and host.
    for m in _URL_USERINFO.finditer(line):
        if not m.group(2).startswith(("$", "{", "<")):
            hide(m.start(1), m.end(2))
    for m in _FLAG.finditer(line):
        if _flag_is_secret(m.group(1)) and not _value_is_placeholder(m.group(2)):
            hide(m.start(2), m.end(2))
    for rx in (_FLAG_USER, _FLAG_P_ATTACHED, _FLAG_P_SPACED, _AUTH_HEADER, _BEARER):
        for m in rx.finditer(line):
            if not _value_is_placeholder(m.group(1)):
                hide(m.start(1), m.end(1))
    for m in _HASH.finditer(line):
        hide(m.start(), m.end())
    hm = _NGINX_HEADER.match(line)
    if hm:
        parts = {p for p in re.split(r"[^a-z0-9]+", hm.group(1).lower()) if p}
        if parts & _HEADER_SECRET_PARTS and not _value_is_placeholder(hm.group(2)):
            hide(hm.start(2), hm.end(2))
    sm = _NGINX_SET.match(line) if kind in (None, "nginx") else None
    if sm:
        v = sm.group(2).strip("\"'")
        if not _value_is_placeholder(sm.group(2)) and (_key_is_secret_named(sm.group(1)) or not _STRUCTURAL.search(v)):
            hide(sm.start(2), sm.end(2))
    tok = high_entropy(line)
    if tok:
        i = line.find(tok)
        hide(i, i + len(tok))
    if not spans:
        return line, []
    spans.sort()
    merged: list[list[Any]] = []
    for a, b, hard in spans:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
            merged[-1][2] = merged[-1][2] or hard
        else:
            merged.append([a, b, hard])
    out, pos, hidden = [], 0, []
    for a, b, hard in merged:
        out.append(line[pos:a])
        piece = line[a:b]
        out.append(REDACTED)
        pos = b
        value = piece.strip("\"'")
        if hard and len(value) >= MIN_HIDDEN and value != REDACTED:
            hidden.append(value)
            # a credential pair (`user:password`) is also a leak when only its password is copied
            if ":" in value and len(value.split(":", 1)[1]) >= MIN_HIDDEN:
                hidden.append(value.split(":", 1)[1])
    out.append(line[pos:])
    return "".join(out), hidden


def redact_text(text: str, kind: str | None = None) -> tuple[str, list[int], set[str]]:
    """A deployment file with its secret values hidden, line for line.

    Returns (redacted text, the line numbers that hid something, the hidden values). The line count never
    changes, so a fact cited against the copy cites the same lines in the file. A `.env` file keeps only the
    values of keys that hold no secret (ENV_KEEP_KEYS), and of references to other variables. A block scalar
    (`|` or `>`) under a secret-named key is hidden through the end of its indented block. The values come
    back only so `validate` can refuse a quote that copies one; they are never written anywhere.
    """
    out, changed, hidden = [], [], set()
    block_indent: int | None = None
    for i, line in enumerate(text.split("\n"), start=1):
        if block_indent is not None:
            indent = len(line) - len(line.lstrip())
            if not line.strip():
                out.append(line)
                continue
            if indent > block_indent:
                value = line.strip()
                out.append(line[:indent] + REDACTED)
                changed.append(i)
                if len(value) >= MIN_HIDDEN:
                    hidden.add(value)
                    hidden.update(w for w in re.findall(r"[^\s\"',]+", value) if len(w) >= MIN_HIDDEN)
                continue
            block_indent = None
        bm = _BLOCK_START.match(line) if kind != "env" else None
        if bm and _key_is_secret_named(bm.group(2)):
            block_indent = len(bm.group(1)) + (2 if line.lstrip().startswith("- ") else 0)
            out.append(line)
            continue
        new, gone = _redact_line(line, kind)
        if new != line:
            changed.append(i)
        hidden.update(gone)
        out.append(new)
    return "\n".join(out), changed, hidden


def _norm(text: str) -> str:
    return " ".join(str(text).split())


def _cited(lines: list[str], evs: list[dict]) -> str:
    parts = []
    for ev in evs:
        a, b = ev["line"], ev.get("end_line") or ev["line"]
        parts.append(" ".join(lines[a - 1:b]))
    return _norm(" ".join(parts))


def _number_in(quote: str, n: int) -> bool:
    """The number stands alone in the quote: not part of a longer number, a name, an address or a version (10.0.80.5)."""
    return re.search(rf"(?<![\w.]){n}(?![\w]|\.\d)", quote) is not None


def _word_in(quote: str, word: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])", quote) is not None


MIN_QUOTE = 4


def _service_errors(s: dict[str, Any], cited: tuple[str, str]) -> list[str]:
    """A deployment service against the lines it cites: its name, image, ports, networks and variable names are there."""
    where, errors = f"deploy service {s['name']}", []
    text = " ".join(cited)

    def absent(what: str, value: str) -> None:
        errors.append(f"{where}: {what} {value!r} is not in the cited lines; cite the lines that show it "
                      "(a service, image, port or network made up or taken from another place is refused)")

    if not _word_in(text, s["name"]):
        absent("name", s["name"])
    if s.get("image") and _norm(s["image"]) not in text:
        absent("image", s["image"])
    for p in s.get("ports") or []:
        if not (_number_in(text, p) if isinstance(p, int) else _norm(p) in text):
            absent("port", str(p))
    for n in s.get("networks") or []:
        if not _word_in(text, n):
            absent("network", n)
    for r in s.get("env_refs") or []:
        if not _word_in(text, r):
            absent("env_ref", r)
    return errors


def echo_errors(frag: dict[str, Any], text: str, kind: str | None = None) -> list[str]:
    """A deployment fact against the file it cites: its quote is in the cited lines, a literal port or path is in
    the quote, and the quote copies no value the redacted copy hides. A service is held to its cited lines.

    The quote may be written from the file or from its redacted copy. Ports and paths are held to the quote only
    for a `literal` fact: a `resolved` one followed a variable to a value that is not on the cited line (a
    recorded deviation, see the plan). A hidden value is refused only as a whole word, and only when it was
    hidden as a secret, so `app` in `app:8000` is not a leak because a `.env` file also says `APP_NAME=app`.
    """
    errors: list[str] = []
    redacted, _, hidden = redact_text(text, kind)
    raw_lines, red_lines = text.split("\n"), redacted.split("\n")
    items = [("exposure " + e["id"], e) for e in frag.get("exposures") or []]
    items += [("deploy setting " + s["key"], s) for s in frag.get("deploy_settings") or []]
    for where, item in items:
        quote = _norm(item["quote"])
        evs = item.get("evidence") or []
        cited = (_cited(raw_lines, evs), _cited(red_lines, evs))
        if len(quote) < MIN_QUOTE or not any(quote in c for c in cited):
            errors.append(f"{where}: quote is not in the cited lines of {frag['file']}, or is shorter than {MIN_QUOTE} characters; "
                          "copy the config text from the lines you cite (a quote made up or taken from another place is refused)")
            continue
        for v in sorted(hidden):
            if _word_in(item["quote"], v):
                errors.append(f"{where}: quote copies a value the redacted copy hides; quote the line with the value left out")
                break
        if where.startswith("exposure ") and item.get("resolution") == "literal":
            for label, n in (("listen.port", (item.get("listen") or {}).get("port")), ("target.port", (item.get("target") or {}).get("port"))):
                if isinstance(n, int) and not _number_in(item["quote"], n):
                    errors.append(f"{where}: {label} {n} is not in the quote; a literal port must be written in the config text quoted "
                                  "(mark it `resolved` when it came from a variable or a default)")
            path = (item.get("path") or "").strip()
            if path and path not in item["quote"]:
                errors.append(f"{where}: path {path!r} is not in the quote; a literal path must be written in the config text quoted")
    for s in frag.get("deploy_services") or []:
        cited = (_cited(raw_lines, s.get("evidence") or []), _cited(red_lines, s.get("evidence") or []))
        # a fact that cites lines outside the file is refused by the evidence check; here it has nothing to be held to
        errors.extend(_service_errors(s, (cited[0], cited[1]))[:])
    return errors


def deploy_file_errors(frag: dict[str, Any], files: dict[str, dict] | None, repo: Path | None, is_pass: bool,
                       warnings: list[str]) -> list[str]:
    """Deployment facts belong to a deployment file, in the format the file is, and are checked against its text."""
    has = [k for k in _FACT_ARRAYS if frag.get(k)]
    if not has:
        return []
    if is_pass:
        return [f"{', '.join(has)} belong to a deployment file's fragment, not a pass fragment"]
    if files is None:
        return []
    info = files.get(frag["file"])
    if info is None:
        return []  # reported as not in the inventory already
    kind = info.get("deploy_kind")
    if not kind:
        return [f"{', '.join(has)} are for deployment files, and {frag['file']} is not one the inventory classed "
                "(compose, Kubernetes, nginx, Dockerfile, Procfile and so on); put them in a fragment of a deployment file"]
    errors = []
    allowed = _SOURCE_KINDS.get(kind, ())
    for e in frag.get("exposures") or []:
        if e["source_kind"] != "other" and allowed and e["source_kind"] not in allowed:
            errors.append(f"exposure {e['id']}: source_kind {e['source_kind']!r} does not match the file, which the inventory classed as {kind}")
    if repo is not None and frag.get("sha256") == info.get("sha256"):
        path = Path(repo) / frag["file"]
        try:
            if path.is_symlink() or not path.is_file():
                return errors
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return errors
        errors.extend(echo_errors(frag, text, kind))
    return errors


def annotation_errors(a: dict[str, Any]) -> list[str]:
    """Type-check an annotation's set and remove against the state or transition schema."""
    root = _schema("fragment")
    kind = "state" if "@" in a["target"] and "#" not in a["target"] else "transition"
    props = root["$defs"][kind]["properties"]
    errors: list[str] = []
    if not a.get("set") and not a.get("remove"):
        errors.append(f"annotation {a['target']}: needs set or remove")
    for k, v in (a.get("set") or {}).items():
        if k in ("id", "from", "to", "evidence") or k not in props:
            errors.append(f"annotation {a['target']}: field {k!r} cannot be set on a {kind}")
            continue
        errors.extend(f"annotation {a['target']}: {e}" for e in schema_validate(v, props[k], root, f"set.{k}"))
    for k in a.get("remove") or []:
        if k in ("id", "from", "to", "event", "source", "confidence", "evidence", "kind") or k not in props:
            errors.append(f"annotation {a['target']}: field {k!r} cannot be removed from a {kind}")
    return errors


def deployment_sides_errors(v: dict[str, Any], files: dict[str, dict] | None = None) -> list[str]:
    """A confirmed deployment finding rests on both sides: the verifier opened the config lines and the code lines
    (`sides_read`), and each side has evidence of its own (`side` on the lines cited). One side is a guess."""
    errors: list[str] = []
    read = set(v.get("sides_read") or [])
    shown = {e.get("side") for e in v.get("evidence") or []}
    for side in ("config", "code"):
        if side not in read:
            errors.append(f"sides_read: a deployment finding is confirmed only when both sides were read; `{side}` is missing")
        elif side not in shown:
            errors.append(f"evidence: a deployment finding needs evidence lines marked side `{side}`, the lines the ruling rests on")
    if files is not None:  # a side is what the file is, not what the verdict calls it
        errors.extend(_evidence_errors(v.get("evidence") or [], files, "evidence"))
        for ev in v.get("evidence") or []:
            info = files.get(ev["file"])
            if info is None or ev.get("side") not in ("config", "code"):
                continue
            is_config = bool(info.get("deploy_kind"))
            if ev["side"] == "config" and not is_config:
                errors.append(f"evidence: {ev['file']} is not a deployment file, so it cannot be a `config` line")
            elif ev["side"] == "code" and is_config:
                errors.append(f"evidence: {ev['file']} is a deployment file, so it cannot be a `code` line")
    return errors


def check_verdict(v: Any, finding_ids: set[str] | None = None, files: dict[str, dict] | None = None,
                  categories: dict[str, str] | None = None) -> list[str]:
    """Return the errors in a verdict. CATEGORIES maps a finding id to its category, so a deployment finding can
    be held to the rule that `confirmed` needs both sides (config and code)."""
    errors = schema_validate(v, _schema("verdict"))
    if not errors and finding_ids is not None and v["finding"] not in finding_ids:
        errors.append(f"finding {v['finding']} is not in the current model (stale verdict)")
    if not errors and v["verdict"] == "confirmed" and not v.get("evidence"):
        errors.append("a confirmed verdict needs evidence lines")
    if not errors and v["verdict"] == "confirmed" and (categories or {}).get(v["finding"]) == "deployment":
        errors.extend(deployment_sides_errors(v, files))
    if not errors:
        errors.extend(_terms_errors(v.get("terms")))
    if not errors and v.get("mechanism") is not None:
        if v["verdict"] == "rejected":
            errors.append("mechanism: a ruled-out finding has no mechanism; say why it is a false alarm in plain instead")
        errors.extend(mechanism_errors(v["mechanism"], files))
    if secret_hits(v):
        errors.append("verdict contains what looks like a secret value")
    return errors


MECH_SENTENCES = (3, 6)  # the overall account: three to six sentences, as the briefs and the schema say


def mechanism_errors(mech: dict[str, Any], files: dict[str, dict] | None = None) -> list[str]:
    """How a finding comes about, as a verifier or explainer wrote it: a short overall account, each step once, a
    step that names a missing or weak check shows the lines it rests on, and those lines are in the inventory."""
    errors: list[str] = []
    lo, hi = MECH_SENTENCES
    n = len(mech.get("overall", []))
    if not lo <= n <= hi:
        errors.append(f"mechanism.overall: {lo} to {hi} plain sentences, one per item, got {n}")
    seen: set[int] = set()
    for i, s in enumerate(mech.get("steps", [])):
        where = f"mechanism.steps[{i}]"
        if s["step"] in seen:
            errors.append(f"{where}: step {s['step']} is explained twice")
        seen.add(s["step"])
        if s["gap"] != "none" and not s.get("evidence"):
            errors.append(f"{where}: a step with a {s['gap']} check needs the evidence lines it rests on")
        for key in ("happens", "lets", "stop"):
            if not s[key].strip():
                errors.append(f"{where}.{key}: is blank")
        if files is not None:
            errors.extend(_evidence_errors(s.get("evidence", []), files, where))
    return errors


def check_explain(rec: Any, finding_ids: set[str] | None = None, files: dict[str, dict] | None = None,
                  ruled_out: set[str] | None = None) -> list[str]:
    """An explain record: how one finding comes about, read from the code. Never for a ruled-out finding."""
    errors = schema_validate(rec, _schema("explain"))
    if not errors and finding_ids is not None and rec["finding"] not in finding_ids:
        errors.append(f"finding {rec['finding']} is not in the current model")
    if not errors and ruled_out and rec["finding"] in ruled_out:
        errors.append(f"finding {rec['finding']} is not one a verifier has kept (confirmed, uncertain, reopened or "
                      "needs a decision): only those get an explanation")
    if not errors:
        errors.extend(mechanism_errors(rec["mechanism"], files))
    if secret_hits(rec):
        errors.append("explain record contains what looks like a secret value")
    return errors


MAX_TERMS = 8


def _terms_errors(terms: Any) -> list[str]:
    """The checker's notes on the code's own words: at most MAX_TERMS, each term once, explained, never a secret."""
    if not terms:
        return []
    errors: list[str] = []
    if len(terms) > MAX_TERMS:
        errors.append(f"terms: at most {MAX_TERMS} words, got {len(terms)}: keep the ones a non-programmer would trip on")
    seen: set[str] = set()
    for i, t in enumerate(terms):
        key = term_key(t["term"])
        if key in seen:
            errors.append(f"terms[{i}]: {t['term']!r} is explained twice")
        seen.add(key)
        for field in ("term", "meaning", "here"):
            if not t[field].strip():
                errors.append(f"terms[{i}].{field}: is blank")
        if len(key.split()) > 4:
            errors.append(f"terms[{i}].term: must be one word or name, not a phrase")
        if "\n" in t["term"]:
            errors.append(f"terms[{i}].term: must be one word or name on one line")
    return errors


def check_fix(rec: Any, finding_ids: set[str] | None = None) -> list[str]:
    errors = schema_validate(rec, _schema("fix"))
    if not errors and finding_ids is not None and rec["finding"] not in finding_ids:
        errors.append(f"finding {rec['finding']} is not in the current model")
    if not errors and rec["status"] == "needs_decision" and not rec.get("decision_needed"):
        errors.append("needs_decision records must say what decision is needed")
    if not errors and rec["status"] in ("fixed", "partial") and not rec.get("files_changed"):
        errors.append("a fixed or partial record must list files_changed")
    if secret_hits(rec):
        errors.append("fix record contains what looks like a secret value")
    return errors


def check_review(rec: Any, finding_ids: set[str] | None = None) -> list[str]:
    errors = schema_validate(rec, _schema("review"))
    if not errors and finding_ids is not None and rec["finding"] not in finding_ids:
        errors.append(f"finding {rec['finding']} is not in the current model")
    if not errors and rec["verdict"] == "accepted":
        if not rec["fixes_defect"]:
            errors.append("an accepted review must find that the change fixes the defect (fixes_defect true)")
        if any(f["blocking"] for f in rec.get("fragility", [])):
            errors.append("an accepted review cannot list a blocking fragility issue: reject it instead")
    if secret_hits(rec):
        errors.append("review contains what looks like a secret value")
    return errors


MISSION_SECTIONS = ("limitations", "decision_order", "actors", "capabilities", "invariants", "non_goals", "context")


def check_mission(mission: Any, privilege_order: list[str] | None = None) -> list[str]:
    errors = schema_validate(mission, _schema("mission"))
    if errors:
        return errors
    seen: set[str] = set()
    for section in MISSION_SECTIONS:
        for item in mission.get(section, []):
            if item["id"] in seen:
                errors.append(f"{section}: id {item['id']!r} is used twice (ids are shared across the whole mission)")
            seen.add(item["id"])
    for section, item in experience_items(mission):
        if item["id"] in seen:
            errors.append(f"experience.{section}: id {item['id']!r} is used twice (ids are shared across the whole mission)")
        seen.add(item["id"])
        if mission.get("source") == "derived" and not item.get("evidence"):
            errors.append(f"experience.{section} {item['id']}: a derived experience item needs evidence (README, copy, "
                          "UI text, design docs); with none, ask it in questions instead")
    actors = {a["id"] for a in mission.get("actors", [])}
    for cap in mission.get("capabilities", []):
        if cap.get("actor") and cap["actor"] not in actors:
            errors.append(f"capability {cap['id']}: actor {cap['actor']!r} is not in actors")
    if privilege_order:
        for a in mission.get("actors", []):
            if a["privilege"] not in privilege_order:
                errors.append(f"actor {a['id']}: privilege {a['privilege']!r} is not in privilege_order {privilege_order}")
    if secret_hits(mission):
        errors.append("mission contains what looks like a secret value")
    return errors


EXPERIENCE_SECTIONS = ("audience", "qualities", "signature_moments", "delight", "anti_goals", "accessibility")


def experience_items(mission: dict[str, Any] | None) -> list[tuple[str, dict[str, Any]]]:
    """(section, item) for every item in the mission's optional experience block."""
    block = (mission or {}).get("experience") or {}
    return [(sec, item) for sec in EXPERIENCE_SECTIONS for item in block.get(sec, [])]


def check_expectations(doc: Any, mission: dict[str, Any] | None, privilege_order: list[str] | None = None) -> list[str]:
    errors = schema_validate(doc, _schema("expectation"))
    if errors:
        return errors
    caps = {c["id"] for c in (mission or {}).get("capabilities", [])}
    invs = {i["id"] for i in (mission or {}).get("invariants", [])}
    seen: set[str] = set()
    for e in doc["expectations"]:
        where = f"expectation {e['id']}"
        if e["id"] in seen:
            errors.append(f"{where}: id used twice")
        seen.add(e["id"])
        if mission is not None and e["for"] not in caps | invs:
            errors.append(f"{where}: `for` {e['for']!r} is not a capability or invariant in the mission")
        if e["kind"] == "absent":
            if not e.get("reason"):
                errors.append(f"{where}: an absent expectation must say what was searched (reason)")
            continue
        if not e.get("to"):
            errors.append(f"{where}: a {e['kind']} expectation needs `to`")
        if e["kind"] == "never" and e["for"] in caps:
            errors.append(f"{where}: `never` binds invariants; capability {e['for']!r} needs reach, exists or absent")
        if e["kind"] in ("reach", "exists", "absent") and e["for"] in invs:
            errors.append(f"{where}: invariant {e['for']!r} is bound with `never`")
        if privilege_order:
            # A misspelt privilege would silently pass a reach and fail a never: refuse it.
            for key in ("require_privilege", "unless_privilege"):
                if e.get(key) and e[key] not in privilege_order:
                    errors.append(f"{where}: {key} {e[key]!r} is not in privilege_order {privilege_order}")
        if e["kind"] == "never" and e.get("to") and "@" not in e["to"] and e.get("unless_from"):
            errors.append(f"{where}: unless_from needs a machine@state target")
    if secret_hits(doc):
        errors.append("expectations contain what looks like a secret value")
    return errors


def check_simplify(rec: Any) -> list[str]:
    errors = schema_validate(rec, _schema("simplify"))
    if not errors:
        for i, p in enumerate(rec["proposals"]):
            if not p["keeps_behaviour"] and p.get("risk") != "high":
                errors.append(f"proposal {i}: a change that alters behaviour is a product decision: mark it risk high")
            for e in p["evidence"]:
                if e["file"] not in rec["covers"]:
                    errors.append(f"proposal {i}: evidence file {e['file']} is not in covers (add it with its sha256)")
    if secret_hits(rec):
        errors.append("simplify record contains what looks like a secret value")
    return errors


OPPORTUNITY_KINDS_NEED_REASON = ("borrowed-idea",)


def check_opportunities(rec: Any) -> list[str]:
    """An opportunities record: schema, evidence inside covers, and a source for a borrowed idea."""
    errors = schema_validate(rec, _schema("opportunity"))
    if not errors:
        covers = rec.get("covers") or {}
        for i, o in enumerate(rec["opportunities"]):
            for e in o["evidence"]:
                if e.get("file") and covers and e["file"] not in covers:
                    errors.append(f"opportunity {i}: evidence file {e['file']} is not in covers (read it, then list it)")
            if o["kind"] in OPPORTUNITY_KINDS_NEED_REASON and not o.get("inspired_by"):
                errors.append(f"opportunity {i}: a borrowed idea must say where it comes from (inspired_by)")
    if secret_hits(rec):
        errors.append("opportunities record contains what looks like a secret value")
    return errors


def inventory_files(out: Path) -> dict[str, dict] | None:
    path = out / "inventory.json"
    if not path.exists():
        return None
    return {f["path"]: f for f in read_json_checked(path, "re-run `statemap inventory`", ("files",))["files"]}


def inventory_repo(out: Path) -> Path | None:
    """The repo root the inventory was taken from, for the checks that read a file's own text."""
    path = out / "inventory.json"
    if not path.exists():
        return None
    try:
        repo = read_json(path).get("repo")
    except (OSError, ValueError, AttributeError):
        return None
    return Path(repo) if isinstance(repo, str) and repo else None


def validate_paths(out: Path, paths: list[Path]) -> tuple[int, list[str]]:
    """Validate fragment files; returns (error count, report lines)."""
    files = inventory_files(out)
    repo = inventory_repo(out)
    report: list[str] = []
    total = 0
    for path in paths:
        try:
            frag = read_json(path)
        except (OSError, ValueError) as exc:
            report.append(f"FAIL {path}: cannot read JSON: {exc}")
            total += 1
            continue
        errors, warnings = check_fragment(frag, files, repo)
        total += len(errors)
        status = "FAIL" if errors else ("WARN" if warnings else "ok")
        report.append(f"{status} {path}")
        report.extend(f"  error: {e}" for e in errors)
        report.extend(f"  warning: {w}" for w in warnings)
    return total, report


def check_planned(doc: Any) -> list[str]:
    """A planned fragment on its own: schema, a machine marked new or extending, references
    inside new machines, unique ids, and no secret values. `planning.model_errors` checks it
    against the model and the mission."""
    errors = schema_validate(doc, _schema("planned"))
    if errors:
        return errors
    seen_m: set[str] = set()
    for m in doc["machines"]:
        where = f"machine {m['id']}"
        if m["id"] in seen_m:
            errors.append(f"{where}: listed twice (put all its planned states and transitions under one entry)")
        seen_m.add(m["id"])
        if bool(m.get("planned")) == bool(m.get("extends")):
            errors.append(f"{where}: mark it planned (a new machine) or extends (adds to a machine in the model), not both "
                          "or neither")
        if m.get("planned") and (not m.get("layer") or not m.get("kind")):
            errors.append(f"{where}: a new machine needs layer and kind")
        states = [s["id"] for s in m["states"]]
        dupes = sorted({s for s in states if states.count(s) > 1})
        if dupes:
            errors.append(f"{where}: duplicate state ids {dupes}")
        tids = [t["id"] for t in m["transitions"]]
        tdupes = sorted({t for t in tids if tids.count(t) > 1})
        if tdupes:
            errors.append(f"{where}: duplicate transition ids {tdupes}")
        if m.get("planned"):
            known = set(states)
            for init in m.get("initial", []):
                if init not in known:
                    errors.append(f"{where}: initial state {init!r} is not in its states")
            if not m.get("initial") and not any(s["kind"] == "initial" for s in m["states"]):
                errors.append(f"{where}: a new machine needs an initial state")
            for t in m["transitions"]:
                for key in ("from", "to", "failure_to"):
                    v = t.get(key)
                    if v and v != "*" and v not in known:
                        errors.append(f"{where} transition {t['id']}: {key} {v!r} is not in its states")
                if t.get("change"):
                    errors.append(f"{where} transition {t['id']}: change needs a machine in the model (extends)")
    if doc.get("status") == "accepted" and not doc.get("accepted"):
        errors.append("status accepted is set only by `statemap plan accept`")
    if secret_hits(doc):
        errors.append("planned fragment contains what looks like a secret value")
    return errors
