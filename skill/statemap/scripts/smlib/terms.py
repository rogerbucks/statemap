"""Terms: which words in a finding a reader may not know, and what each one means.

Two sources, one answer:

* statemap's own words (stage, path, finding, verifier...) come from the glossary file
  `glossary/statemap.glossary.json`: a plain meaning and a short example for each;
* the code's own words (a function name, a field, a technical word like index or hash) come from the
  checker, who adds a `terms` list to the verdict: each with a general meaning and what it is and does
  *here*. `S verdicts` stores them on the finding as `verdict_terms`.

`terms_for_finding` returns the ones that actually appear in the finding's visible text, so the report
can make exactly those words expandable. The wording lives in the data, not here.
"""

from __future__ import annotations

import re
from typing import Any

from .util import SKILL_DIR, read_json

GLOSSARY_FILE = SKILL_DIR / "glossary" / "statemap.glossary.json"

_WORD = r"A-Za-z0-9_"
_SPLIT = re.compile(r"[\s_-]+")
_QUOTES = "'\"\u2018\u2019\u201c\u201d"
_GSPLIT = re.compile(rf"[\s_{_QUOTES}-]+")  # glossary wording: spaces, hyphens and quotes join words; underscores do not
_CODE_SPAN = re.compile(r"`[^`\n]*`")


def term_key(term: str) -> str:
    """One key for a term however it is written: case, a trailing (), and _ - or spaces between words do not matter."""
    t = term.strip().lower()
    if t.endswith("()"):
        t = t[:-2]
    return " ".join(w for w in _SPLIT.split(t) if w)


def _mask_code(text: str) -> str:
    """Backtick code spans blanked out (same length), so statemap's own words are not found inside code."""
    return _CODE_SPAN.sub(lambda m: " " * len(m.group(0)), text)


_IRREGULAR = {"index": "indices", "matrix": "matrices", "vertex": "vertices", "criterion": "criteria", "datum": "data",
              "analysis": "analyses", "schema": "schemas"}


def _plural(word: str) -> str:
    """A regex for one word and its plural: states, entries, matches."""
    w = re.escape(word)
    irregular = _IRREGULAR.get(word.lower())
    if irregular:
        return rf"(?:{w}(?:es|s)?|{re.escape(irregular)})"
    if re.search(r"[^aeiou]y$", word, re.I):
        return re.escape(word[:-1]) + r"(?:y|ies)"
    if re.search(r"(?:s|x|z|ch|sh)$", word, re.I):
        return w + r"(?:es)?"
    return w + r"s?"


def form_pattern(form: str, checker: bool = False) -> str:
    """A whole-word, plural-aware regex for a term.

    A checker term (a code name) treats spaces, hyphens and underscores as interchangeable. A glossary word is
    stricter: it is never found inside an identifier, a dotted name, a file path or a `module:Name` reference.
    """
    form = form.strip()
    if form.endswith("()"):
        form = form[:-2]
    words = [w for w in (_SPLIT if checker else _GSPLIT).split(form) if w]
    if not words:
        return ""
    sep = r"[\s_-]+" if checker else rf"[\s{_QUOTES}-]+"
    body = sep.join([re.escape(w) for w in words[:-1]] + [_plural(words[-1])])
    if checker:
        return rf"(?<![{_WORD}]){body}(?![{_WORD}])"
    return rf"(?<![{_WORD}/\\])(?<![{_WORD}][.:])(?<!/){body}(?![{_WORD}/\\]|[.:][{_WORD}])"


class Glossary:
    """statemap's own words, compiled for matching."""

    def __init__(self, doc: dict[str, Any]):
        self.entries: list[dict[str, Any]] = doc.get("terms", [])
        self._rx = [self._compile(e) for e in self.entries]

    @staticmethod
    def _compile(entry: dict[str, Any]) -> re.Pattern[str]:
        forms = entry["match"] if entry.get("match") else [entry["term"], *entry.get("aliases", [])]
        pats = [p for p in (form_pattern(f) for f in sorted(forms, key=len, reverse=True)) if p]
        return re.compile("|".join(pats), re.I)

    def matches(self, text: str) -> list[tuple[int, int, dict[str, Any], str]]:
        out = []
        text = _mask_code(text)
        for entry, rx in zip(self.entries, self._rx):
            for m in rx.finditer(text):
                out.append((m.start(), m.end(), entry, m.group(0)))
        return out


_DEFAULT: Glossary | None = None


def load_glossary(path: Any = None) -> Glossary:
    """The shipped glossary (cached), or the one at `path`."""
    global _DEFAULT
    if path is not None:
        return Glossary(read_json(path))
    if _DEFAULT is None:
        _DEFAULT = Glossary(read_json(GLOSSARY_FILE))
    return _DEFAULT


def glossary_errors(doc: Any) -> list[str]:
    """Problems in a glossary document: shape, duplicates, and wording that is too long for a reader."""
    if not isinstance(doc, dict) or not isinstance(doc.get("terms"), list):
        return ["glossary: needs a `terms` list"]
    errors: list[str] = []
    seen: dict[str, str] = {}
    for i, e in enumerate(doc["terms"]):
        where = f"terms[{i}]"
        if not isinstance(e, dict):
            errors.append(f"{where}: expected an object")
            continue
        for key in ("term", "meaning", "example"):
            if not isinstance(e.get(key), str) or not e[key].strip():
                errors.append(f"{where} ({e.get('term')!r}): needs a non-empty {key}")
        aliases = e.get("aliases", [])
        if not isinstance(aliases, list) or not all(isinstance(a, str) and a.strip() for a in aliases):
            errors.append(f"{where} ({e.get('term')!r}): aliases must be a list of words")
            aliases = []
        if not isinstance(e.get("term"), str):
            continue
        match = e.get("match", [])
        if not isinstance(match, list) or not all(isinstance(a, str) and a.strip() for a in match):
            errors.append(f"{where} ({e.get('term')!r}): match must be a list of words")
            match = []
        for form in (match or [e["term"], *aliases]):
            key = " ".join(_GSPLIT.split(form.strip().lower()))
            if key in seen and seen[key] != e["term"]:
                errors.append(f"{where}: {form!r} is already a form of {seen[key]!r}")
            seen[key] = e["term"]
        if isinstance(e.get("meaning"), str):
            if len(e["meaning"]) > 260 or len(re.findall(r"[.!?](?:\s|$)", e["meaning"])) > 2:
                errors.append(f"{where} ({e['term']!r}): the meaning must be one or two short sentences")
        if isinstance(e.get("example"), str) and len(e["example"]) > 200:
            errors.append(f"{where} ({e['term']!r}): the example must be short")
    return errors


def finding_texts(finding: dict[str, Any], model: dict[str, Any] | None = None) -> list[str]:
    """The words of a finding a reader can see, in the order the report shows them: the plain card first
    (what, why, impact, what to do, how sure), then the technical message, suggestion and the verifier's reasoning.
    With no model only what the finding itself carries is used."""
    texts: list[str] = []
    if model is not None:
        from . import plain  # imported late: plain does not need this module

        p = plain.plain_finding(finding, model)
        texts += [p.get(k, "") for k in ("what", "why", "impact", "todo", "sure", "ruled_out")]
        if finding.get("status") != "rejected":  # how it happens, as the card's "How this happens" shows it
            texts += plain.mechanism_text(plain.mechanism(finding, model))
    else:
        texts += [finding.get("verdict_plain", ""), finding.get("verdict_impact", "")]
    texts += [finding.get("message", ""), finding.get("suggestion", ""), finding.get("verdict_reason", "")]
    seen: set[str] = set()
    out = []
    for t in texts:
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def terms_for_finding(finding: dict[str, Any], glossary: Glossary | dict[str, Any] | None = None,
                      model: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The terms that appear in this finding's visible text, each with its meaning.

    Glossary entries come first, then the checker's notes on the code's own words, each group by order of first
    appearance. Matching is whole-word, case-insensitive and plural-aware (a checker term also matches with its
    underscores, hyphens or spaces swapped). Where text could match two terms, the longer one wins, and the
    checker's note beats the glossary. Each result has `term`, `meaning`, `source` ("glossary" or "checker"),
    `found` (the exact wording used, for the report to link) and either `example` (glossary) or `here` (checker).
    """
    if glossary is None:
        glossary = load_glossary()
    elif isinstance(glossary, dict):
        glossary = Glossary(glossary)
    checker = [t for t in finding.get("verdict_terms") or [] if isinstance(t, dict) and t.get("term")]
    checker_rx = [(t, re.compile(p, re.I)) for t in checker if (p := form_pattern(t["term"], checker=True))]
    texts = finding_texts(finding, model)

    # one entry per (text, term); a span claimed by a longer or higher-priority match is not claimed twice
    found: dict[tuple[str, str], dict[str, Any]] = {}
    order: dict[tuple[str, str], tuple[int, int]] = {}
    for ti, text in enumerate(texts):
        hits = [(s, e, 0, "glossary", ent, w) for s, e, ent, w in glossary.matches(text)]
        for t, rx in checker_rx:
            hits += [(m.start(), m.end(), 1, "checker", t, m.group(0)) for m in rx.finditer(text)]
        taken: list[tuple[int, int]] = []
        # longest first, then the checker's note, then leftmost
        for s, e, _prio, source, ent, word in sorted(hits, key=lambda h: (h[0] - h[1], -h[2], h[0])):
            if any(s < te and ts < e for ts, te in taken):
                continue
            taken.append((s, e))
            key = (source, term_key(ent["term"]))
            if key not in found:
                rec = {"term": ent["term"], "meaning": ent["meaning"], "source": source, "found": []}
                rec["here" if source == "checker" else "example"] = ent["here" if source == "checker" else "example"]
                found[key] = rec
                order[key] = (ti, s)
            elif (ti, s) < order[key]:
                order[key] = (ti, s)
            if word not in found[key]["found"]:
                found[key]["found"].append(word)
    ranked = sorted(found, key=lambda k: (k[0] != "glossary", order[k]))
    return [found[k] for k in ranked]
