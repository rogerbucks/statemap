"""Plain-language wording for the report: written for someone with no context, at about a 12-year-old's reading level.

Everything the report says in words (what a finding means, why it matters, what happens if it is left,
what a machine is, what makes an arrow happen) is built here, so the wording lives in one place and a
test can check that every check has some. The technical names (check id, finding id, machine id,
evidence links) stay in the report too, but smaller and below.

Words used on purpose: a *stage* is a state, a *move* is a transition, a *machine* is a small picture of one
part of the program: the stages it can be in and what moves it from one to the next.
"""

from __future__ import annotations

import json
import re
from typing import Any

from . import logic

SEV_PLAIN = {
    "critical": "Fix first: an attacker or a user could do real harm.",
    "high": "Serious: should be fixed soon.",
    "medium": "Worth fixing: it can cause trouble in some cases.",
    "low": "Minor: a rough edge or a small risk.",
    "info": "A note, not a problem.",
}

KIND_PLAIN = {
    "function": "a function (a named piece of code that does one job)",
    "workflow": "a workflow (a series of steps people or programs follow)",
    "entity": "a thing the program keeps track of, which changes over time",
    "job": "a job that runs by itself, in the background",
    "ui": "a screen or part of the user interface",
    "component": "a big building block of the program",
}

STATE_KIND_PLAIN = {
    "initial": "where it starts",
    "normal": "a step along the way",
    "wait": "waiting for something",
    "terminal": "finished: nothing more happens",
    "error": "something went wrong",
}

VERBS = {
    "get": "gets", "set": "sets", "load": "loads", "save": "saves", "write": "writes", "read": "reads", "build": "builds",
    "render": "draws", "check": "checks", "run": "runs", "apply": "applies", "add": "adds", "make": "makes", "parse": "reads and understands",
    "validate": "checks", "find": "finds", "list": "lists", "show": "shows", "print": "prints", "create": "creates", "delete": "deletes",
    "remove": "removes", "update": "updates", "send": "sends", "fetch": "fetches", "handle": "handles", "start": "starts", "stop": "stops",
    "open": "opens", "close": "closes", "init": "sets up", "merge": "merges", "match": "matches", "compute": "works out",
    "collect": "collects", "extract": "pulls out", "format": "formats", "resolve": "works out", "verify": "checks", "move": "moves",
}


def humanise(name: str) -> str:
    """`nothing_to_work_back` -> `nothing to work back`; camelCase too."""
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name.strip("_"))
    return re.sub(r"[_\-]+", " ", s).strip() or name


def short_name(machine_id: str) -> str:
    """The last part of a machine id: `smlib.cli:_plan_action` -> `_plan_action`."""
    return re.split(r"[:/]", machine_id)[-1]


def is_internal(machine_id: str) -> bool:
    """A leading underscore is how Python marks a helper meant for use inside its own file."""
    return short_name(machine_id).startswith("_")


def machine_title(m: dict[str, Any]) -> str:
    """A heading in words: no leading underscore (that is said as 'internal helper' beside it)."""
    base = humanise(short_name(m["id"]))
    return base[:1].upper() + base[1:] if base else m["id"]


def machine_ref(m: dict[str, Any] | None) -> str:
    """How a sentence names a machine: in words. The code name lives in the technical line under the card."""
    if not m:
        return "the code"
    name = f"“{humanise(short_name(m['id']))}”"
    kind = m.get("kind")
    if kind == "function":
        return f"the {'internal helper ' if is_internal(m['id']) else ''}function {name}"
    if kind == "workflow":
        return f"the {name} workflow"
    if kind == "ui":
        return f"the {name} screen"
    if kind == "job":
        return f"the {name} job"
    if kind == "entity":
        return f"the {name} record"
    return f"the {name} part"


def summary_of(m: dict[str, Any], model: dict[str, Any] | None = None) -> str:
    """One plain sentence on what the machine is. The extractor's own `summary` wins; otherwise the name is turned into words."""
    own = (m.get("summary") or "").strip()
    if own:
        return own if own.endswith((".", "!", "?")) else own + "."
    kind = m.get("kind")
    name = short_name(m["id"])
    words = humanise(name).split()
    if kind == "function" and words:
        first, rest = words[0].lower(), " ".join(words[1:])
        if first == "cmd" and rest:
            return f"Runs the `{rest}` command."
        if first == "main" and not rest:
            return "The starting point: it reads what was typed and hands the job to the right part."
        if first in VERBS:
            return f"{VERBS[first].capitalize()} {rest or 'its input'}.".replace("  ", " ")
        used = [c for c in callers_of(m, model) if c != "…"] if model else []
        helper = "A helper" if is_internal(m["id"]) else "A function"
        by = f" used by {', '.join('`' + short_name(c) + '`' for c in used)}" if used else ""
        return f"{helper}{by} that does the “{' '.join(words)}” step."
    if kind == "workflow":
        return f"The steps of “{humanise(name)}”, in the order they can happen."
    if kind == "entity":
        return f"Follows “{humanise(name)}” as it changes over time."
    if kind == "ui":
        return f"What the person sees and can do on “{humanise(name)}”."
    if kind == "job":
        return f"A background job, “{humanise(name)}”."
    if kind == "component":
        return f"The “{humanise(name)}” building block and how it links to the others."
    return f"“{humanise(name)}”."


def callers_of(m: dict[str, Any], model: dict[str, Any], limit: int = 3) -> list[str]:
    """Machines that call or signal this one, from the event table."""
    from .model import event_key
    names: list[str] = []
    for t in m["transitions"]:
        if t["from"] in m.get("initial", []) or t.get("entry"):
            ev = model.get("events", {}).get(event_key(t.get("channel"), t["event"]))
            for e in (ev or {}).get("emitters", []):
                if e["machine"] != m["id"] and e["machine"] not in names:
                    names.append(e["machine"])
    return names[:limit] + (["…"] if len(names) > limit else [])


def starts_text(m: dict[str, Any], model: dict[str, Any]) -> str:
    """What starts the machine, in words."""
    entries = [t for t in m["transitions"] if t.get("entry")]
    callers = [c for c in callers_of(m, model) if c != "…"]
    kind = m.get("kind")
    if entries:
        outside = ", ".join(f"`{t.get('channel') or 'internal'}:{t['event']}`" for t in entries[:3])
        return f"It starts from outside the code: {outside} (an “entry point”: something a user, a timer or another system does)."
    if kind == "function":
        if len(callers) == 1:
            return f"It starts when `{callers[0]}` calls it."
        who = f", such as {', '.join('`' + c + '`' for c in callers)}" if callers else ""
        return f"It starts when another part of the program calls it{who}."
    if kind == "entity":
        return "It starts when the thing is first created."
    if kind == "job":
        return "It starts by itself, on a timer or when work is queued."
    if kind == "ui":
        return "It starts when the person opens this screen."
    if kind == "workflow":
        return "It starts at the first step marked below."
    return "It starts at the marked first stage."


def state_name(s: dict[str, Any] | str) -> str:
    """A stage's name in words (underscores mean nothing to a reader)."""
    return humanise(s if isinstance(s, str) else (s.get("label") or s["id"]))


def stage_words(m: dict[str, Any] | None, sid: str) -> str:
    """A stage of a machine by its id, in the same words the drawing and the rest of the report use for it: its
    plain label when it has one, else its id made readable."""
    for s in (m or {}).get("states", []):
        if s["id"] == sid:
            return state_name(s)
    return state_name(sid)


def guard_plain(guard: str) -> str:
    """A condition turned into a readable one. Only safe rewrites: the original stays in the tooltip and the table."""
    g = " ".join(guard.split())
    g = re.sub(r"\s*==\s*", " is ", g)
    g = re.sub(r"\s*!=\s*", " is not ", g)
    g = re.sub(r"(^|\band\s+|\bor\s+|\()not\s+(?=[\w.])", r"\1no ", g)
    g = g.replace("&&", " and ").replace("||", " or ")
    return g


OPS_PLAIN = {"==": "is", "!=": "is not", "<": "is less than", "<=": "is at most", ">": "is more than", ">=": "is at least",
             "in": "is one of", "not in": "is not one of"}


def state_auto(s: dict[str, Any] | str) -> bool:
    """True when a stage's words were made from its code name, because nobody wrote a plain label."""
    return isinstance(s, dict) and not s.get("label")  # "any stage" and undeclared ids are not stages anyone could label


def move_auto(t: dict[str, Any]) -> bool:
    return not t.get("label")


def term_text(g: dict[str, Any]) -> str:
    name = humanise(g["var"].replace(".", " "))
    if "var2" in g:
        return f"{name} {OPS_PLAIN.get(g['op'], g['op'])} {humanise(g['var2'].replace('.', ' '))}"
    val = g["value"]
    if isinstance(val, list):
        val = ", ".join(f"“{x}”" if isinstance(x, str) else json.dumps(x) for x in val) or "(nothing)"
    else:
        val = f"“{val}”" if isinstance(val, str) else json.dumps(val)
    return f"{name} {OPS_PLAIN.get(g['op'], g['op'])} {val}"


def cond_node(expr: Any, depth: int = 0) -> dict[str, Any]:
    """A condition tree ready to show: {'k': 'term'|'call'|'all'|'any'|'not', 'text', 'code', 'kids'}.
    A leaf's `code` is the condition as the code writes it."""
    if isinstance(expr, list):
        expr = {"all": expr}
    if depth > 24 or not isinstance(expr, dict):
        return {"k": "term", "text": "(too deeply nested to show)", "code": "", "kids": []}
    if "op" in expr:
        other = expr["var2"] if "var2" in expr else json.dumps(expr["value"])
        return {"k": "term", "text": term_text(expr), "code": f"{expr['var']} {expr['op']} {other}", "kids": []}
    if "call" in expr:
        return {"k": "call", "text": f"{expr['call']} is true (a call the review treats as an unknown yes or no)", "code": expr["call"], "kids": []}
    if "not" in expr:
        return {"k": "not", "text": "", "code": "", "kids": [cond_node(expr["not"], depth + 1)]}
    kind = "all" if "all" in expr else "any"
    return {"k": kind, "text": "", "code": "", "kids": [cond_node(x, depth + 1) for x in expr[kind]]}


def cond_text(n: dict[str, Any], top: bool = True) -> str:
    """The same tree on one line: 'a and (b or c)'."""
    if n["k"] in ("term", "call"):
        return n["text"] if n["k"] == "term" else n["code"] + " is true"
    if n["k"] == "not":
        return "not (" + cond_text(n["kids"][0], False) + ")"
    word = " and " if n["k"] == "all" else " or "
    s = word.join(cond_text(k, False) for k in n["kids"])
    return s if top or len(n["kids"]) < 2 else f"({s})"


def is_flat(n: dict[str, Any]) -> bool:
    """An AND of comparisons only: shown as the simple list."""
    return n["k"] == "all" and all(k["k"] in ("term", "call") for k in n["kids"])


def condition_list(t: dict[str, Any]) -> list[str]:
    """A move's conditions as plain lines, from `guard_expr`; the guard's own words (or its plain label) when there is none.
    A flat AND gives one line per term; anything with any / not / nesting gives one line that says it all."""
    if t.get("guard_expr") is not None and t["guard_expr"] != []:
        node = cond_node(t["guard_expr"])
        if is_flat(node):
            return [k["text"] if k["k"] == "term" else k["code"] + " is true" for k in node["kids"]]
        return [cond_text(node)]
    if t.get("guard"):
        return [guard_plain(t["guard"])]  # the label says what makes the move happen; the guard's own words are the condition
    return []


def edge_phrase(t: dict[str, Any], m: dict[str, Any]) -> str:
    """What makes this path happen: the plain label if the extractor wrote one, else the condition, else the trigger.
    Never just the function's own name."""
    if t.get("label"):
        return t["label"].strip().rstrip(".")
    if t.get("guard"):
        return "if " + guard_plain(t["guard"])
    ev = t["event"]
    own = short_name(m["id"]).lstrip("_")
    if ev.split(".")[-1].lstrip("_") == own:
        return "every time it is called" if t["from"] in m.get("initial", []) else "straight after"
    ch = t.get("channel")
    if t["from"] != "*" and ch in (None, "internal"):
        return f"next, as `{ev}` happens"
    return f"when `{ev}` happens"


def edge_short(t: dict[str, Any], m: dict[str, Any], limit: int = 26) -> str:
    p = edge_phrase(t, m)
    p = re.sub(r"^(if|when) ", "", p)
    p = p.replace("`", "")
    return p if len(p) <= limit else p[:limit - 1].rstrip() + "…"


def edge_sentence(t: dict[str, Any], m: dict[str, Any], states: dict[str, dict[str, Any]]) -> str:
    """'From start, if the action is feature, it goes to feature proposed.' (with code spans for the report's md())"""
    frm = "any stage" if t["from"] == "*" else f"**{state_name(states.get(t['from'], t['from']))}**"
    to = f"**{state_name(states.get(t['to'], t['to']))}**"
    verb = "it goes to" if t["from"] != t["to"] else "it stays in"
    return f"From {frm}, {edge_phrase(t, m)}, {verb} {to}."


# ---------- findings ----------
#
# Each check has: what (one sentence: what is wrong), why (why it matters), impact (what happens if it is not fixed),
# todo (what to do). Fields in {braces} are filled from the finding: who, subject, state, res, event, t_from, t_to,
# t_event, a, b, n_machines, n_writers, message. A check missing here fails test_plain.

T = dict  # readability

FINDING_TEXT: dict[str, dict[str, str]] = {
    "no-initial-state": T(
        what="Nobody marked where {who} begins.",
        why="Without a starting point, we cannot tell which parts of it can ever happen, so every other check on it is guesswork.",
        impact="Real problems in it can stay hidden, and the picture of it cannot be trusted.",
        todo="Mark the stage it begins in."),
    "unreachable-state": T(
        what="The stage “{state}” in {who} can never be reached.",
        why="Nothing leads to it, so either the code that should lead there is missing, or the stage is left over and does nothing.",
        impact="Work that was meant to happen there never happens, or dead code piles up and confuses the next person.",
        todo="Add the missing way in, or delete the stage if it is no longer needed."),
    "dead-end-state": T(
        what="Once {who} reaches “{state}”, it is stuck: there is no way out.",
        why="Anything that arrives there stays there, and nothing tells the person or program waiting on it.",
        impact="Jobs can hang or get lost without any message, and someone has to notice and clean up by hand.",
        todo="Add a way out of that stage, or mark it as a proper end if stopping there is on purpose."),
    "wait-without-timeout": T(
        what="{who} waits at “{state}” with no time limit and no way to cancel.",
        why="If the thing it is waiting for never arrives, it waits for ever.",
        impact="A stuck job holds on to its resources, and nobody finds out until someone asks why nothing happened.",
        todo="Add a time limit or a cancel path out of the waiting stage."),
    "no-failure-state": T(
        what="{who} has steps that can fail, but nowhere to record that they failed.",
        why="With no stage for “something went wrong”, a failure looks the same as nothing happening, or as success.",
        impact="Errors go unnoticed and cannot be retried or reported.",
        todo="Add an error stage and send the failing steps to it."),
    "undeclared-state-ref": T(
        what="A step in {who} points at a stage called “{state}” that no file defines.",
        why="The step leads somewhere that does not exist in the picture, so the picture and the code disagree.",
        impact="The step may break at run time, or the review cannot follow what happens next.",
        todo="Define the stage, or fix the name in the step."),
    "orphan-emit": T(
        what="The program sends the message `{event}`, but nothing is listening for it.",
        why="A message nobody receives does nothing. Either the receiver is missing or the sender is not needed.",
        impact="Something that was meant to happen after this message never happens.",
        todo="Add the listener, or mark the message as one that leaves the program on purpose (for example, to another system)."),
    "orphan-consume": T(
        what="{who} waits for the message `{event}`, but nothing in the program sends it.",
        why="If nothing ever sends it, this part never starts or never moves on.",
        impact="A feature may look finished but never run, and nobody gets an error.",
        todo="Find what should send it (it may be in a file that was not read), or mark this as a starting point from outside."),
    "unresolved-ref": T(
        what="The file `{file}` mentions {kind} `{symbol}`, but it does not exist anywhere in the project.",
        why="A name that points at nothing is usually a typo, a deleted file or a missing piece.",
        impact="The code that uses it may crash, or quietly skip its job.",
        todo="Fix the name, or add the missing piece."),
    "broken-link": T(
        what="The file `{file}` points at `{symbol}`, which does not exist in the review's picture of the project.",
        why="A link that leads nowhere means the pieces of the picture do not join up.",
        impact="The review cannot follow the path, so problems along it can be missed.",
        todo="Fix the target name, or add what it points to."),
    "declared-not-implemented": T(
        what="{who} is supposed to move from “{t_from}” to “{t_to}”, but no code was seen doing it.",
        why="The plan says it can happen. The code does not do it, or the review missed where.",
        impact="A promised behaviour may not exist, so people rely on something that is not there.",
        todo="Write the missing code, or take the move out of the plan."),
    "orphan-consume-call": T(
        what="Nothing in the program was seen calling `{event}`, in {who}.",
        why="A piece of code nobody calls does nothing. Either the caller is missing, "
            "or it is called some way the review could not see (for example, through a list of functions).",
        impact="Something that should happen never happens, or the code is left over and confuses the next reader.",
        todo="Find what should call it, or remove it if it is not needed."),
    "orphan-component": T(
        what="The building block “{state}” is never used: nothing starts it and nothing calls it.",
        why="Either it is left-over code, or the thing that should start it is missing.",
        impact="Dead code costs time to read and maintain, or a feature quietly does not run.",
        todo="Connect it to what should use it, or remove it."),
    "nondeterministic-transition": T(
        what="In {who}, one situation (“{t_from}”) can lead to two different results, “{a_to}” and “{b_to}”, because the conditions overlap.",
        why="When both conditions are true at once, the program has to pick one, and nothing says which.",
        impact="It may behave differently from one run to the next, which makes bugs hard to repeat and fix.",
        todo="Rewrite the conditions so only one can be true, or say clearly which one wins."),
    "uncovered-case": T(
        what="In {who}, from “{t_from}” there are conditions for what happens next, but none of them covers the case where {eg}.",
        why="When a case has no matching condition, the program does nothing or falls through, and a reader cannot tell if that is on purpose.",
        impact="That case can get stuck or be handled in a way nobody planned, with no message.",
        todo="If something should happen in that case, add a condition for it. If nothing should, say so in the code."),
    "unsatisfiable-guard": T(
        what="A condition in {who} can never be true, so the step behind it never happens.",
        why="Code behind an impossible condition is dead, which usually means a mistake in the condition.",
        impact="A feature that looks present never runs.",
        todo="Fix the condition, or remove the step."),
    "terminal-with-exit": T(
        what="“{t_from}” in {who} is marked as the end, yet a step leaves it for “{t_to}”.",
        why="An end that is not an end means the picture or the code is wrong.",
        impact="Work may carry on after it should have stopped.",
        todo="Decide which is right: remove the exit, or stop calling the stage an end."),
    "cannot-finish": T(
        what="From {states} in {who}, nothing ever reaches a finish or an error: it can go round and round for ever.",
        why="A loop with no exit does not stop on its own.",
        impact="A job can spin for ever, using up time and power, or a request never gets an answer.",
        todo="Add an exit (success, failure or time-out), or mark it as meant to run for ever."),
    "error-to-success": T(
        what="In {who}, the “{t_from}” error leads to “{t_to}”, so a failure can look like it worked.",
        why="Whoever called it cannot tell the two apart.",
        impact="Failures are treated as good news: wrong results are used, and problems are not retried or reported.",
        todo="Give failure its own ending and let the caller handle it."),
    "undeclared-transition": T(
        what="The code in {who} moves from “{t_from}” to “{t_to}”, which the plan does not allow.",
        why="The plan and the code disagree about what may happen.",
        impact="Someone relying on the plan can be surprised, and safety rules written in it may not hold.",
        todo="Add the move to the plan if it is fine, or stop the code doing it."),
    "state-kind-conflict": T(
        what="The stage “{state}” in {who} is described in two different ways in different files.",
        why="One of the descriptions is wrong, and the review cannot tell which.",
        impact="Checks on that stage may be wrong either way.",
        todo="Make the files agree."),
    "machine-conflict": T(
        what="Two files describe {who} in ways that do not match.",
        why="One of the descriptions is wrong, and the review cannot tell which.",
        impact="Checks on it may be wrong either way.",
        todo="Make the files agree."),
    "unhandled-failure": T(
        what="A step in {who} can fail, but nothing deals with the failure.",
        why="When something goes wrong, the program has no plan for it.",
        impact="A crash, a half-finished job or a silent wrong result, with nobody told.",
        todo="Say where a failure should go (an error stage, a retry or a message to the user)."),
    "retry-not-idempotent": T(
        what="A step in {who} is tried again after a failure, but doing it twice has a side effect.",
        why="If the first try half-worked, the second try repeats part of the job (for example, charging a customer twice).",
        impact="Duplicate records, double charges or repeated messages.",
        todo="Make the step safe to repeat (for example, with a unique key), or do not retry it."),
    "unguarded-shared-write": T(
        what="Parts of the program save to {res} with no lock, so two runs at the same time could overwrite each other.",
        why="If two runs save together, the last one wins and the other one's work is lost, or the file ends up half one and half the other.",
        impact="Lost or garbled data that is hard to trace, but only when two runs overlap, so it shows up rarely and is hard to repeat.",
        todo="Add a lock, a version check, or make one part the only one that writes."),
    "privilege-escalation": T(
        what="A step in {who} gives someone more power (from “{priv_from}” to “{priv_to}”) without properly checking who they are.",
        why="Anyone who can reach the step could get rights they should not have.",
        impact="A visitor could act as an admin: read or change things that are not theirs.",
        todo="Require sign-in and a permission check on that step."),
    "unguarded-boundary": T(
        what="A step in {who} takes in data from outside, or acts for the outside world, with no check on who is asking or what they sent.",
        why="Outside input cannot be trusted: it can be missing, wrong or hostile.",
        impact="Bad data gets in, or someone who should not be allowed does something.",
        todo="Check who is asking and check what they sent, at the point where it comes in."),
    "dx-exposed-privileged-route": T(
        what="The route {subject} is published by the deployment files, and nothing checks who is asking: not the code, and not the proxy in front.",
        why="This route is meant for people with special rights, such as an admin, so only they should be able to use it.",
        impact="Anyone who can reach that address could do what only an admin should do, unless something outside the repo blocks it.",
        todo="Add a sign-in and permission check to the route, or an auth rule where it is published, or stop publishing it."),
    "dx-internal-published": T(
        what="{subject} is something that should stay private, such as a database, but the deployment files open it to the outside.",
        why="A database or cache is meant to be talked to only by the program next to it, not by strangers.",
        impact="Anyone who can reach that address could try to read or change the data, unless something outside the repo blocks it.",
        todo="Stop publishing it, or limit it to this machine or a private network."),
    "dx-debug-in-prod": T(
        what="Debug mode is switched on in a deployment file that looks like the real, live setup ({subject}), and the code reads that setting.",
        why="Debug mode is for developers: when something goes wrong it can show the inside of the program to whoever is looking.",
        impact="A visitor could see settings, file names or even secrets in an error page, and get help breaking in.",
        todo="Turn debug off in the live file and keep it for the developer's own setup."),
    "dx-ops-endpoint-exposed": T(
        what="The page {subject} is for people who run the system, and it is open to everyone, with no check in front of it.",
        why="Pages like this show how the system is doing, and what they show can include real people's details or inside information.",
        impact="Strangers could read information that helps them attack the system or that belongs to its users.",
        todo="Keep the page on a private port or network, or put a sign-in check in front of it."),
    "dx-edge-auth-bypass": T(
        what="The page {subject} is protected by a check at the front door on one path, but a second path in goes round that check.",
        why="The page does not check who is asking, because it counts on the front door. The second path never goes past the front door.",
        impact="Someone who finds the second path gets in without signing in, even though the page looks protected.",
        todo="Close the second path, or send it past the same check, or let the page check for itself."),
    "dx-forwarded-identity-spoofable": T(
        what="The page {subject} believes a name that a header says the visitor has, and some ways in do not wipe that header first.",
        why="A header is just text that the visitor can write. It is only trustworthy if the system in front always replaces it.",
        impact="A visitor could write someone else's name in the header and be treated as that person.",
        todo="Make every way in replace or remove that header, and close any way in that skips the front door."),
    "dx-tls-off": T(
        what="{subject} is switched to plain, unlocked connections, or it skips the check that it is talking to the right server.",
        why="Without the lock, what travels is readable by anyone on the way, and without the check, a fake server can pose as the real one.",
        impact="Passwords, cookies and other private data could be read or changed on the way.",
        todo="Use a locked connection, redirect plain requests to it, and keep the certificate check on."),
    "dx-env-divergence": T(
        what="{subject} looks more open in the file labelled prod than in the file labelled staging.",
        why="A staging file is often locked down on purpose. When the prod-labelled file drops a lock or a limit the staging one has, that may be a slip, not a plan.",
        impact="A rule or setting that the staging file limits may be less limited in the file labelled prod, as that config publishes it. This does not show what is actually reachable.",
        todo="Check that the file labelled prod is meant to be more open. If not, give it the same lock or the same limit as the staging file."),
    "dx-unmatched-exposure": T(
        what="The deployment files publish {subject}, but no route in the code matches it.",
        why="Either the review missed the route, or the config is out of date and points at something that does not exist.",
        impact="Nothing breaks from this alone. But the review cannot say what that address does, so it cannot check it.",
        todo="Check that the route exists. If it does, read it again with its full path. If not, remove the rule."),
    "auth-bypass-path": T(
        what="There is a way in from outside that reaches a protected place without the sign-in or permission it needs.",
        why="The protected place expects someone who has proved who they are, but this path never asks.",
        impact="Someone could reach things meant only for signed-in or admin users.",
        todo="Add the missing check along the path, or close the path."),
    "taint-to-sink": T(
        what="Text from outside travels into a risky action (such as a database command or a shell command) without being cleaned first.",
        why="If the text is crafted to look like a command, the program may run it.",
        impact="An attacker could read or change data, or run their own commands (an “injection” attack).",
        todo="Clean or escape the text before use, or use a safe method that keeps text and commands apart."),
    "secret-in-code": T(
        what="A password or key seems to be written straight into the code ({where}).",
        why="Anyone who can read the code, now or later, can read the secret. It also stays in the history after deletion.",
        impact="Someone could use it to get into a system. It cannot be made safe again until it is changed.",
        todo="Move it to a safe place, read it when the program runs, and change the secret."),
    "ui-async-feedback": T(
        what="The person does something on screen ({who}) that takes time, but the screen does not tell them how it went.",
        why="With no sign of progress or of an error, people cannot tell if it worked.",
        impact="People click again, give up, or think it worked when it failed.",
        todo="Show that it is working, and show a clear message if it fails."),
    "ui-no-empty-state": T(
        what="“{state}” in {who} shows a list, but nothing says what the person sees when the list is empty.",
        why="A blank screen looks broken to a new user.",
        impact="First-time users get confused and may leave.",
        todo="Add a friendly empty screen that says what goes here and how to add the first thing."),
    "ui-dead-end-screen": T(
        what="The screen “{state}” in {who} gives the person no way to go on.",
        why="People who arrive there are stuck.",
        impact="They have to close the app or reload to carry on.",
        todo="Add a way on: try again, go back, close, or a link home."),
    "ui-destructive-unconfirmed": T(
        what="An action on screen in {who} deletes or destroys something with no “are you sure?” step and no undo.",
        why="A slip of the finger cannot be taken back.",
        impact="People lose their work or data by accident.",
        todo="Ask first and say what will be lost, or let the person undo it."),
    "ui-friction": T(
        what="Reaching “{cap_text}” takes more steps than it should.",
        why="Every extra step is a place where people give up.",
        impact="A key feature is harder to reach than it should be, so fewer people use it.",
        todo="Cut steps, or put the feature closer to the start."),
    "mission-capability": T(
        what="The project promised “{cap_text}”, but the review could not find it working in full.",
        why="This is something the project said it must do.",
        impact="The project does not yet do something it promised, or does it only on a path that has other problems.",
        todo="Build the missing piece, or fix the problems on its path."),
    "mission-invariant": T(
        what="A rule the project set is broken: “{cap_text}”.",
        why="This is a rule the project said must always hold.",
        impact="The rule can be broken, so what the project promised may not be true.",
        todo="Remove or block the move that breaks the rule, or record why it is allowed."),
    "promoted-opportunity": T(
        what="Idea to follow up: {cap_text}.",
        why="A person chose to follow up this idea.",
        impact="Nothing breaks if it is left, but the improvement does not happen.",
        todo="Decide whether to do it, and how much it is worth."),
    "equivalent-states": T(
        what="{states} in {who} all behave in exactly the same way.",
        why="Stages that do the same thing can be merged, which makes the code shorter and easier to follow.",
        impact="Nothing breaks. The code stays longer and harder to read than it needs to be.",
        todo="Merge them into one stage."),
    "duplicate-transition": T(
        what="Two steps in {who} do exactly the same thing from “{t_from}”.",
        why="The same job written twice means a fix to one can be forgotten in the other.",
        impact="Nothing breaks today. The two copies can drift apart and cause bugs later.",
        todo="Keep one, and send both callers to it."),
    "duplicate-machine": T(
        what="{machines} have the same stages and moves under different names: the code looks copied.",
        why="Copied code has to be fixed in every copy.",
        impact="Nothing breaks today. Fixes get missed in one copy, and the copies drift apart.",
        todo="Keep one copy and make the others use it."),
    "repeated-auth-check": T(
        what="A step in {who} checks permission again, though every way to it has already checked.",
        why="A second check is slower and noisier. But it is also a safety net if the step gets used from somewhere new.",
        impact="Nothing breaks. It costs a little speed and clarity.",
        todo="Remove the repeat only if nothing else calls this code. Otherwise keep it."),
    "simplify-proposal": T(
        what="{summary}",
        why="Less code is easier to read, test and change.",
        impact="Nothing breaks. The code stays bigger than it needs to be.",
        todo="Follow the suggestion, if you agree it keeps the same behaviour."),
}

# Used when a check has no template (a check added later, or a design finding about a plan): the tool's own sentence, with a note.
GENERIC = T(
    what="{message}",
    why="The review's own check flagged this as a possible problem.",
    impact="If it is real, it may cause the kind of trouble the check name describes.",
    todo="Read the evidence below and decide.")

CATEGORY_WHY = {  # appended to GENERIC's why, in words
    "security": "It is about security: who may do what.",
    "error": "It is about what happens when something goes wrong.",
    "paradox": "It is about parts of the design that disagree.",
    "missing-link": "It is about two things that should join up and do not.",
    "missing-state": "It is about a case the design does not cover.",
    "experience": "It is about how it feels to the person using it.",
    "simplify": "It is about code that could be simpler.",
    "mission": "It is about the project's stated purpose.",
    "design": "It is about a plan, not about code that exists yet.",
    "deployment": "It is about what the deployment files publish, read against the code that answers it.",
}


class _Safe(dict):
    def __missing__(self, key: str) -> str:
        return "…"


def _transition(model: dict[str, Any], mid: str | None, tid: str) -> dict[str, Any] | None:
    for m in model.get("machines", []):
        if m["id"] == mid:
            for t in m["transitions"]:
                if t["id"] == tid:
                    return t
    return None


def _machine(model: dict[str, Any], mid: str | None) -> dict[str, Any] | None:
    for m in model.get("machines", []):
        if m["id"] == mid:
            return m
    return None


def resource_plain(res: str) -> str:
    kind, _, rest = res.partition(":")
    names = {"file": "the file", "db": "the database record", "table": "the database table", "cache": "the cache entry"}
    return f"{names[kind]} `{rest}`" if rest and kind in names else f"`{res}`"


def _values(f: dict[str, Any], model: dict[str, Any]) -> dict[str, str]:
    mid, subj = f.get("machine"), f.get("subject", "")
    m = _machine(model, mid)
    v: dict[str, str] = {"who": machine_ref(m), "subject": subj, "message": f["message"].rstrip(),
                         "state": "", "event": subj, "res": resource_plain(subj), "file": "", "kind": "", "symbol": "",
                         "where": subj, "eg": ""}
    tid = subj.split(":")[-1] if ":" in subj else subj
    if f["check"] == "undeclared-state-ref":
        t_id, _, end = subj.partition(":")
        v["state"] = stage_words(m, end)
        tid = t_id
    elif f["check"] in ("unreachable-state", "dead-end-state", "wait-without-timeout", "state-kind-conflict",
                        "ui-no-empty-state", "ui-dead-end-screen", "orphan-component"):
        v["state"] = stage_words(m, subj)
    if f["check"] in ("mission-capability", "mission-invariant", "ui-friction") and ":" in subj:
        cid = subj.split(":", 1)[1]
        row = next((r for r in model.get("mission_status", []) if r["id"] == cid), None)
        v["cap_text"] = (row or {}).get("text", cid).rstrip(".")
    if f["check"] == "promoted-opportunity":
        o = next((o for o in model.get("opportunities", []) if o["id"] == subj), None)
        v["cap_text"] = (o or {}).get("title", subj).rstrip(".")
    if f["check"] == "broken-link":
        v["file"], _, v["symbol"] = subj.partition(":")
    if f["check"] == "unresolved-ref":
        parts = subj.split(":", 2)
        if len(parts) == 3:
            v["file"], v["kind"], v["symbol"] = parts
    if f["check"] == "cannot-finish":
        v["states"] = ", ".join(f"“{stage_words(m, s)}”" for s in subj.split(",")[:6])
    if f["check"] == "equivalent-states":
        v["states"] = " and ".join(f"“{stage_words(m, s)}”" for s in subj.split(",")[:4])
    if f["check"] == "duplicate-machine":
        v["machines"] = ", ".join(f"`{i}`" for i in subj.split("|")[:4])
    if f["check"] == "nondeterministic-transition":
        a, b = (subj.split("|") + ["", ""])[:2]
        ta, tb = _transition(model, mid, a), _transition(model, mid, b)
        v["t_from"] = stage_words(m, (ta or {}).get("from", "…"))
        v["a_to"], v["b_to"] = stage_words(m, (ta or {}).get("to", "…")), stage_words(m, (tb or {}).get("to", "…"))
        if ta and tb and ta.get("guard_expr") is not None and tb.get("guard_expr") is not None:
            verdict, wit = logic.solve(logic.both(ta["guard_expr"], tb["guard_expr"]))
            if verdict == logic.SAT and wit:
                v["eg"] = f"For example, when {logic.example_text(wit)}, both apply."
            elif verdict == logic.UNKNOWN:
                v["eg"] = "The review could not work out by itself whether they can both be true, so a person or reviewer needs to read them."
    elif f["check"] == "uncovered-case":
        m_ = re.search(r"none applies when (.*)\.$", f["message"])
        v["eg"] = m_.group(1) if m_ else "some values"
        v["t_from"] = stage_words(m, subj.split("|")[0])
    elif f["check"] == "duplicate-transition":
        a = subj.split("|")[0]
        v["t_from"] = stage_words(m, (_transition(model, mid, a) or {}).get("from", "…"))
    else:
        t = _transition(model, mid, tid)
        if t:
            v["t_from"], v["t_to"], v["t_event"] = stage_words(m, t["from"]), stage_words(m, t["to"]), t["event"]
    if f["check"] == "privilege-escalation":
        m_ = re.search(r"from `([^`]+)` to `([^`]+)`", f["message"])
        v["priv_from"], v["priv_to"] = m_.groups() if m_ else ("a lower level", "a higher level")
    if f["check"] == "simplify-proposal":
        txt = re.sub(r"^\(Stale:[^)]*\)\s*", "", f["message"])
        txt = re.sub(r"^\[[^\]]+\]\s*", "", txt)
        v["summary"] = re.sub(r"\s*\(about \d+ lines? fewer\)\s*$", "", txt).rstrip()
    if f["check"] == "secret-in-code":
        m_ = re.search(r"written into the code at (\S+)", f["message"])
        v["where"] = m_.group(1) if m_ else subj
    return v


def plain_finding(f: dict[str, Any], model: dict[str, Any]) -> dict[str, str]:
    """what / why / impact / todo / sure for one finding, in plain words.
    A verifier's own one-line `verdict_plain` and `verdict_impact` replace the template's text when present."""
    key = f["check"]
    if key == "orphan-consume" and f.get("subject", "").startswith("call:"):
        key = "orphan-consume-call"
    tpl = FINDING_TEXT.get(key)
    base = dict(tpl or GENERIC)
    if tpl is None:
        base["why"] = (GENERIC["why"] + " " + CATEGORY_WHY.get(f.get("category", ""), "")).strip()
    vals = _Safe(_values(f, model))
    out = {k: s.format_map(vals).strip() for k, s in base.items()}
    if f["check"] == "nondeterministic-transition" and vals.get("eg"):
        out["why"] = f"{out['why']} {vals['eg']}"  # a worked example: the values that make both conditions true
    out = {k: (v[:1].upper() + v[1:] if v else v) for k, v in out.items()}
    if f.get("suggestion") and tpl is None:
        out["todo"] = f["suggestion"]
    status = f.get("status", "candidate")
    if status in ("confirmed", "reopened", "needs_decision", "fixed") and f.get("verdict_plain"):
        out["what"] = f["verdict_plain"]
    if f.get("verdict_impact") and status != "rejected":
        out["impact"] = f["verdict_impact"]
    out["sure"] = sure_text(f)
    if f["message"].startswith("(Stale:") or f.get("stale"):
        out["sure"] += " The code has changed since the idea was written, so check that it still applies."
    out["ruled_out"] = ruled_out_reason(f)
    return out


def sure_text(f: dict[str, Any]) -> str:
    """How sure we are, in words: the verifier's ruling."""
    by = f.get("verifier")
    who = f"({by})" if by else "(a second reader)"
    status = f.get("status", "candidate")
    note = f.get("verdict_plain") if status in ("uncertain", "rejected", "candidate") else ""
    table = {
        "candidate": "Not checked yet. The tool found this by pattern, and no one has read the code to see if it is true.",
        "confirmed": f"Fairly sure. Someone checked the code {who} and found the problem is real.",
        "uncertain": "Not sure. The checker could not settle it from the code, or the checkers disagreed.",
        "fixed": "A fix was made. We are waiting for the next run to show it is gone.",
        "reopened": "The fix did not work: the problem is still there.",
        "needs_decision": "A person has to decide what to do: automatic fixes did not settle it.",
        "resolved": "Fixed: the problem is no longer in the code.",
        "rejected": f"Ruled out. Someone checked the code {who} and found this is a false alarm.",
    }
    return table.get(status, "Status: " + status.replace("_", " ") + ".") + (f" {note}" if note else "")


def ruled_out_reason(f: dict[str, Any]) -> str:
    """The plain reason a rejected finding was a false alarm: the verifier's one-liner, else their ruling, else a note that none was given."""
    return f.get("verdict_plain") or f.get("verdict_reason") or "The checker did not give a reason."


# ---------- walks: how you get to a problem, step by step ----------
#
# A walk is the ordered list of moves from where a machine starts to the place a finding is about, each with a plain
# caption. The report prints it as a numbered list (so it works with no script and in print) and the page script
# animates it on request. Normal flow is the same thing for the shortest way from the start to a finish.

def _plain_text(s: str) -> str:
    return re.sub(r"[`*]", "", s)


def _num(m: dict[str, Any], tid: str) -> int | None:
    for n, t in enumerate(m["transitions"], 1):
        if t["id"] == tid:
            return n
    return None


def shortest_path(m: dict[str, Any], goal: set[str]) -> list[dict[str, Any]] | None:
    """Fewest moves from a starting stage to any stage in `goal`; [] if already there; None if unreachable."""
    from collections import deque
    start = [s for s in m.get("initial", []) if s in {x["id"] for x in m["states"]}] or [s["id"] for s in m["states"] if s["kind"] == "initial"]
    out: dict[str, list[dict[str, Any]]] = {}
    for t in m["transitions"]:
        if t["from"] != "*":
            out.setdefault(t["from"], []).append(t)
    seen = {s: [] for s in start}
    queue = deque(start)
    while queue:
        cur = queue.popleft()
        if cur in goal:
            return seen[cur]
        for t in out.get(cur, []):
            if t["to"] not in seen:
                seen[t["to"]] = seen[cur] + [t]
                queue.append(t["to"])
    return None


def _step(m: dict[str, Any], t: dict[str, Any], i: int, lead: str = "") -> dict[str, Any]:
    sts = {s["id"]: s for s in m["states"]}
    return {"m": m["id"], "n": _num(m, t["id"]), "state": t["to"], "problem": False,
            "caption": _plain_text(f"{lead}{edge_sentence(t, m, sts)}") if lead else _plain_text(f"Step {i}. {edge_sentence(t, m, sts)}")}


def walk_for_finding(f: dict[str, Any], model: dict[str, Any], what: str) -> list[dict[str, Any]]:
    """Steps that lead to the finding, ending with the problem itself. No steps lead nowhere: then one caption says why."""
    mid, subj = f.get("machine"), f.get("subject", "")
    m = _machine(model, mid)
    problem = _plain_text(what)
    if f.get("path") and all("#" in p for p in f["path"]):  # a path across machines (auth bypass, taint)
        steps = []
        for i, p in enumerate(f["path"], 1):
            pm, _, tid = p.partition("#")
            mm = _machine(model, pm)
            t = _transition(model, pm, tid)
            if mm and t:
                st = _step(mm, t, i)
                st["caption"] = _plain_text(f"Step {i}. In {machine_ref(mm)}: {edge_sentence(t, mm, {s['id']: s for s in mm['states']})}")
                steps.append(st)
        steps.append({"m": steps[-1]["m"] if steps else mid, "n": steps[-1]["n"] if steps else None, "state": steps[-1]["state"] if steps else None,
                      "problem": True, "caption": f"The problem: {problem}"})
        return steps
    if not m:
        return [{"m": None, "n": None, "state": None, "problem": True,
                 "caption": f"This is about the project's files, not one machine, so there is no path to follow. The problem: {problem}"}]
    tid = subj.split(":")[-1] if ":" in subj else subj
    parts = [x for x in re.split(r"[|,]", tid) if x]
    ids_t = {t["id"] for t in m["transitions"]}
    ids_s = {s["id"] for s in m["states"]}
    target_t = next((x for x in parts if x in ids_t), None)
    target_s = next((x for x in parts if x in ids_s), None)
    if target_t is None and f["check"] == "unguarded-shared-write":
        target_t = next((t["id"] for t in m["transitions"] if subj in t.get("writes", []) and not t.get("locked")), None)
    steps: list[dict[str, Any]] = []
    if target_t:
        t = next(x for x in m["transitions"] if x["id"] == target_t)
        goal = None if t["from"] == "*" else {t["from"]}
        path = shortest_path(m, goal) if goal else []
        if path is None:
            return [{"m": m["id"], "n": _num(m, t["id"]), "state": t["from"], "problem": True,
                     "caption": _plain_text(f"No way in from the start leads to “{stage_words(m, t['from'])}”, "
                                        f"so this move can never be reached from where it begins. {problem}")}]
        steps = [_step(m, x, i) for i, x in enumerate(path, 1)]
        last = _step(m, t, len(steps) + 1)
        last["caption"] = _plain_text(f"Then: {edge_sentence(t, m, {s['id']: s for s in m['states']})} The problem: {problem}")
        last["problem"] = True
        return steps + [last]
    if target_s:
        path = shortest_path(m, {target_s})
        if path is None:
            return [{"m": m["id"], "n": None, "state": target_s, "problem": True,
                     "caption": _plain_text(f"Nothing leads to “{stage_words(m, target_s)}” from where the machine starts. The problem: {problem}")}]
        steps = [_step(m, x, i) for i, x in enumerate(path, 1)]
        steps.append({"m": m["id"], "n": steps[-1]["n"] if steps else None, "state": target_s, "problem": True,
                      "caption": _plain_text(f"It ends up in “{stage_words(m, target_s)}”. The problem: {problem}")})
        return steps
    return [{"m": m["id"], "n": None, "state": None, "problem": True, "caption": f"The problem: {problem} This is about the whole machine, "
                                              "so no single path is highlighted."}]


def normal_flow(m: dict[str, Any]) -> list[dict[str, Any]]:
    """The shortest way from the start to a finish that is not an error: what 'working properly' looks like."""
    ends = {s["id"] for s in m["states"] if s["kind"] == "terminal"}
    path = shortest_path(m, ends) if ends else None
    if not path:
        return []
    steps = [_step(m, t, i) for i, t in enumerate(path, 1)]
    steps.append({"m": m["id"], "n": steps[-1]["n"], "state": steps[-1]["state"], "problem": False, "end": True,
                  "caption": f"It finishes in “{stage_words(m, steps[-1]['state'])}”."})
    return steps


def state_explain(m: dict[str, Any], sid: str) -> dict[str, Any]:
    """Context for one stage: what it is, how you get here, what happens next. Plain text lines, no markup."""
    sts = {s["id"]: s for s in m["states"]}
    s = sts.get(sid, {"id": sid, "kind": "normal"})
    ins = [(n, t) for n, t in enumerate(m["transitions"], 1) if t["to"] == sid]
    outs = [(n, t) for n, t in enumerate(m["transitions"], 1) if t["from"] in (sid, "*")]
    what = f"“{state_name(s)}” is {STATE_KIND_PLAIN.get(s['kind'], 'a step along the way')}."
    if sid in m.get("initial", []):
        what += " It is where this machine starts."
    none_in = "It is the starting point." if sid in m.get("initial", []) else "Nothing leads here."
    none_out = "Nothing: this is an ending." if s["kind"] == "terminal" else "Nothing: nothing leaves this stage."
    return {"title": state_name(s), "what": what,
            "before": [f"Path {n}: " + _plain_text(edge_sentence(t, m, sts)) for n, t in ins] or [none_in],
            "next": [f"Path {n}: " + _plain_text(edge_sentence(t, m, sts)) for n, t in outs] or [none_out]}


GLOSSARY = {
    "machine": "a small picture of one part of the program: the stages it can be in and what moves it from one to the next.",
    "stage": "one situation a machine can be in (for example, “waiting for payment”). Drawn as a box.",
    "path": "a move from one stage to another, drawn as an arrow with a number. The list under each picture says in words when it happens.",
    "finding": "something the checks think may be wrong. A second reader checks it against the code before we call it real.",
    "false alarm": "a finding the second reader checked and found not to be true. They are kept, collapsed, so you can see what was ruled out and why.",
    "internal helper": "a function meant to be used only inside its own file (its name starts with an underscore).",
    "entry point": "a place where something from outside the code (a person, a timer, another system) starts it.",
    "exposure": "one way in that a deployment file publishes: a route a proxy passes on, a port a container opens, or a listener. The map shows what it reaches in the code.",
    "edge check": "a sign-in or permission check that sits in front of the program (in the proxy or gateway), not in the code. The map names it, and says where it applies.",
    "public-facing": "published on all addresses, through a load balancer or through an ingress rule. It says what the files publish, not who can really get there: firewalls and other controls outside the repo are not visible.",
}

# ---------- the exposure map: what a deployment file publishes, in words ----------
#
# The join (deploy.py) derives a scope for every exposure; these are the words the report uses for it. No sentence
# here says "reachable from the internet", "safe" or "production": a file publishes on a public-facing mechanism
# and nothing in the repo blocks it, an environment is named by the rule that decided it, and an absent route is
# "not published by the files read". render_deploy.wording_problems holds the report to that.

SCOPE_PLAIN = {
    "public": "public-facing",
    "cluster": "inside the cluster or network only",
    "host-local": "this machine only",
    "unknown": "scope not known",
}
SCOPE_MEANS = {
    "public": "published on all addresses, or through a load balancer or an ingress rule: what the files read publish, not proof that anyone can get there",
    "cluster": "not published by the files read: they give it only a network-internal address or service type",
    "host-local": "the files read bind it to this machine only",
    "unknown": "the files read do not say enough to tell",
}
ENV_PLAIN = {"prod": "marked prod", "staging": "marked staging", "dev": "marked dev", "test": "marked test",
             "unknown": "unlabelled environment"}
RESOLUTION_PLAIN = {"literal": "written out in the file", "resolved": "a variable followed to its value, so less certain",
                    "partial": "only partly readable, so findings from it are capped at not settled",
                    "unrendered": "a template that was not rendered, so findings from it are capped at not settled"}
CODE_AUTH_NONE = "no check in the code"


def edge_check_words(auth: dict[str, Any] | None) -> str:
    """The check in front of an exposure, in words: its kind, its name, where it applies and what it skips. Never
    invented: no check is "none read", and a check with no path scope says its scope is not shown."""
    if not auth:
        return "no edge check read"
    name = f" `{auth['name']}`" if auth.get("name") else ""
    where = f" on `{auth['applies_to']}`" if auth.get("applies_to") else ", path scope not shown"
    skips = f", skipping {', '.join('`' + e + '`' for e in auth['except'])}" if auth.get("except") else ""
    return f"edge check: {auth.get('kind', 'a check')}{name}{where}{skips}"


def edge_cover_words(covering: list[dict[str, Any]], skipped: list[dict[str, Any]]) -> str:
    """The same, from the join's result: the checks credited for a way in, and those read but not credited, each with
    its scope, what it skips and why it is not credited. Without the "edge check:" lead, for a chip or a list."""
    def one(c: dict[str, Any]) -> str:
        name = f" `{c['name']}`" if c.get("name") else ""
        scope = f" on `{c['applies_to']}`" if c.get("shown", True) else ", path scope not shown"
        skips = f", skipping {', '.join('`' + e + '`' for e in c['except'])}" if c.get("except") else ""
        return f"{c.get('kind', 'a check')}{name}{scope}{skips}"
    parts = [one(c) for c in covering]
    parts += [f"{one(c)} (not credited: {c.get('why', 'not shown to cover this path')})" for c in skipped]
    return "; ".join(parts)


def code_check_words(auth: list[str] | None, requires: str | None = None) -> str:
    """What the code itself checks on a handler, in words (the names the extractor wrote), and what the handler needs."""
    have = ", ".join(auth) if auth else CODE_AUTH_NONE
    return f"{have}" + (f"; needs {requires}" if requires and requires != "anonymous" else "")


# ---------- how this happens: the mechanism behind a finding ----------
#
# A walk says *where* a problem is; the mechanism says *how* it comes about: what feature or behaviour exists, who
# can reach it, what check is there, what check is missing or too weak, and so what happens. It answers the two
# questions a reader asks first: "is there a feature that allows this, or is something just not taken away?" and
# "why can they get through without the right?".
#
# Two sources. A verifier (or an explainer) who read the code writes one, with evidence lines: shown as "checked
# against the code". Otherwise it is built here from the model alone, and every sentence says so ("the model
# shows"): it never states a fact about the code that the model does not record. Its steps line up with the walk's
# steps, one for one, so the drawing can show each step's own explanation.

GAP_KINDS = ("missing", "weak", "wrong_place", "bypassed", "none")
GAP_WORDS = {"missing": "missing", "weak": "too weak", "wrong_place": "in the wrong place", "bypassed": "got round",
             "none": ""}
SOURCE_WORDS = {"verified": "checked against the code", "explained": "checked against the code",
                "model": "from the model, not yet checked against the code"}
MARK_MAX = 24  # characters in the short note drawn beside a line; a longer one is shown as a numbered marker

CHANNEL_TRIGGER = {"http": "a web request", "queue": "a message from a queue", "cli": "a command typed at the command line",
                   "ui": "something the person does on the screen", "cron": "a timer", "external": "something outside the code",
                   "db": "a change in the database", "handoff": "a hand-off from another part"}
SINK_WORDS = {"sql": "a database command", "shell": "a command run on the computer", "eval": "code the program runs",
              "deserialise": "data turned back into program objects", "html": "a web page", "file": "a file path",
              "path": "a file path", "redirect": "a web address the visitor is sent to", "log": "a log line"}


def _q(name: str) -> str:
    return f"“{name}”"


def _states(m: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    return {s["id"]: s for s in (m or {}).get("states", [])}


def _stage(m: dict[str, Any] | None, sid: str | None) -> str:
    """A stage in words, quoted: its plain label if it has one."""
    if not sid or sid == "*":
        return "any stage"
    return _q(state_name(_states(m).get(sid, sid)))


def _level(m: dict[str, Any] | None, priv: str) -> str:
    """A privilege level, quoted, with the stage it belongs to in brackets when the machine has one: “user” (signed in)."""
    for s in (m or {}).get("states", []):
        if s.get("privilege") == priv and s.get("label"):
            return f"{_q(priv)} ({s['label'].rstrip('.')})"
    return _q(priv)


def _trigger(t: dict[str, Any]) -> str:
    """What starts a move, in words, with the event as the code names it."""
    ch = t.get("channel") or "internal"
    if t.get("entry") or ch in CHANNEL_TRIGGER:
        who = CHANNEL_TRIGGER.get(ch, f"a “{ch}” event")
        return f"{who} (`{t['event']}`)" + (" from outside the code" if t.get("entry") else "")
    return f"`{t['event']}` happening inside the program"


def _auth_words(model: dict[str, Any], m: dict[str, Any] | None, auth: list[str]) -> str:
    from .checks import IDENTITY_CHECKS
    order = model.get("privilege_order", [])
    parts = []
    for a in auth:
        if a in order:
            parts.append(f"a check for {_level(m, a)}")
        elif IDENTITY_CHECKS.search(a):
            parts.append(f"a {_q(a)} check, which proves who someone is")
        else:
            parts.append(f"a {_q(a)} check, which does not prove who someone is")
    return " and ".join(parts)


def _proven(model: dict[str, Any], auth: list[str] | None) -> str | None:
    """The highest level the checks prove, by name; None when they prove nothing."""
    from .checks import proven_rank
    order = model.get("privilege_order", [])
    r = proven_rank(model, auth)
    return order[r] if auth and 0 <= r < len(order) and r > 0 else None


def _checks_sentence(model: dict[str, Any], m: dict[str, Any] | None, t: dict[str, Any]) -> str:
    if t.get("auth"):
        return f"On this move the model records {_auth_words(model, m, t['auth'])}."
    return "The model records no sign-in or permission check on this move."


def _move_text(t: dict[str, Any], m: dict[str, Any]) -> str:
    return _plain_text(edge_sentence(t, m, _states(m)))


def _lets(model: dict[str, Any], m: dict[str, Any], t: dict[str, Any]) -> str:
    """What lets a move happen, from the model: what starts it, its condition, the checks recorded on it."""
    bits = [f"It is started by {_trigger(t)}."]
    cond = condition_list(t)
    bits.append(f"It happens only if {'; and '.join(cond)}." if cond else "The model shows no condition on it.")
    if t.get("auth") or t.get("entry") or t.get("crosses_boundary") or t.get("untrusted_input"):
        bits.append(_checks_sentence(model, m, t))
    if t.get("untrusted_input"):
        bits.append("The model marks what it takes in as untrusted: it could be anything someone sends.")
    if t.get("writes"):
        bits.append("It saves to " + ", ".join(f"`{w}`" for w in t["writes"][:4]) + ".")
    return " ".join(bits)


MARK_FILLER = ("here", "there", "too", "shown", "at all", "yet", "again", "anywhere")  # closing words a note reads whole without


def short_mark(text: str) -> str:
    """A note written longer than MARK_MAX, made short again without ever cutting a sentence or adding "…": only by
    dropping closing filler ("no admin check here" is "no admin check"), and only if what is left fits. Otherwise the
    note comes back whole, and the drawing shows a numbered marker for it instead."""
    text = " ".join(text.split())
    short = text
    while len(short) > MARK_MAX:
        word = next((w for w in MARK_FILLER if short.lower().endswith(" " + w)), None)
        if not word:
            return text
        short = short[:-len(word)].rstrip(" ,;:–-—")
    return short


def weak_mark(auth: list[str], need: str) -> str:
    """The note on a check that proves too little, as short as it can be said whole: "checks user only, not admin"."""
    names = ", ".join(dict.fromkeys(auth))
    for t in (f"checks {names} only, not {need}", f"{names} only, not {need}", f"checks {names}, not {need}",
              f"only {names}, no {need}", f"no {need} check here", f"no {need} check", "no check for this"):
        if len(t) <= MARK_MAX:
            return t
    return "no check for this"


def missing_mark(need: str) -> str:
    return next((t for t in (f"no {need} check here", f"no {need} check") if len(t) <= MARK_MAX), "no check for this")


def weak_mark_full(auth: list[str], need: str) -> str:
    """The whole note on a check that proves too little: kept as the full note when the short one fell back to the
    generic phrase, so the who and what stay reachable."""
    return f"checks {', '.join(dict.fromkeys(auth))} only, not {need}"


def missing_mark_full(need: str) -> str:
    return f"no {need} check here"


def mark_fields(text: str, full: str | None = None) -> dict[str, str]:
    """`mark` is what the drawing may write beside the line (at most MARK_MAX characters when it can be said so; longer
    means the drawing shows a numbered marker instead); `mark_full` is the whole note, kept when `mark` is shorter."""
    if full and " ".join(full.split()) != " ".join(text.split()):  # a short phrase standing for a longer, whole note
        return {"mark": " ".join(text.split()), "mark_full": " ".join(full.split())}
    full = " ".join(text.split())
    short = short_mark(full)
    return {"mark": short} | ({"mark_full": full} if short != full else {})


def _ev(node: dict[str, Any] | None, limit: int = 4) -> list[dict[str, Any]]:
    return [dict(e) for e in (node or {}).get("evidence", [])[:limit] if e.get("file") and e.get("line")]


def _step_rec(n: int, happens: str, lets: str, evidence: list[dict[str, Any]], stop: str, gap: str,
              question: str, answer: str, mark: str = "", line: str = "", mark_full: str = "") -> dict[str, Any]:
    rec = {"step": n, "happens": happens, "lets": lets, "evidence": evidence, "stop": stop, "gap": gap,
           "question": question, "answer": answer}
    if mark:
        rec.update(mark_fields(mark, mark_full or None))
    if line:  # the step's own short line, where the usual one ("No check here: …") would only repeat the step before
        rec["line"] = line
    return rec


def _walk_moves(steps: list[dict[str, Any]], model: dict[str, Any]) -> list[tuple[dict[str, Any] | None, dict[str, Any] | None, bool]]:
    """For each walk step: its machine, its move (None for a step about a stage), and whether it is the closing
    result of a path (the extra step a path finding ends with, on the same move as the step before it)."""
    out = []
    prev_n = prev_m = None
    for i, st in enumerate(steps):
        m = _machine(model, st.get("m"))
        t = m["transitions"][st["n"] - 1] if m and st.get("n") and 0 < st["n"] <= len(m["transitions"]) else None
        result = bool(st.get("problem") and i > 0 and st.get("n") == prev_n and st.get("m") == prev_m)
        out.append((m, None if result else t, result))
        prev_n, prev_m = st.get("n"), st.get("m")
    return out


def _ordinary_step(n: int, model: dict[str, Any], m: dict[str, Any], t: dict[str, Any], why: str = "") -> dict[str, Any]:
    return _step_rec(n, _move_text(t, m), _lets(model, m, t), _ev(t),
                     why or "Nothing needs to stop this step: it is an ordinary way along.", "none",
                     "Why is this step shown?",
                     "It is the shortest way, in the model, from where this part starts to where the problem is.")


def _escalation(f: dict[str, Any], model: dict[str, Any], steps: list[dict[str, Any]]) -> dict[str, Any] | None:
    m = _machine(model, f.get("machine"))
    frm, _, tid = f.get("subject", "").partition(":")
    t = _transition(model, f.get("machine"), tid)
    if not m or not t:
        return None
    sts = _states(m)
    pa, pb = sts.get(frm, {}).get("privilege"), sts.get(t["to"], {}).get("privilege")
    if not pa or not pb:
        return None
    auth = t.get("auth") or []
    proven = _proven(model, auth)
    who = machine_ref(m)
    overall = [
        f"The model shows a feature in {who}: {_trigger(t)}, which moves someone from {_stage(m, frm)} (level {_q(pa)}) "
        f"to {_stage(m, t['to'])} (level {_q(pb)}).",
        f"Anyone who has reached {_stage(m, frm)} can use it" + (", just by sending it." if t.get("entry") else "."),
        (f"The only check the model records on it is {_auth_words(model, m, auth)}, which proves no more than "
         f"{_q(proven or pa)}." if auth else "The model records no sign-in or permission check on it."),
        f"Nothing on it checks for {_q(pb)}, the level it hands out, so anyone at {_q(pa)} can make themselves {_q(pb)} this way.",
        f"This is not {_q(pb)} access left behind: before the move the person is only {_q(pa)}; the move itself grants "
        f"{_q(pb)}" + (f" (the model shows it saving {', '.join('`' + w + '`' for w in t['writes'][:3])})" if t.get("writes") else "") + ".",
    ]
    gap = "weak" if auth else "missing"
    mark = weak_mark(auth, pb) if auth else missing_mark(pb)
    mark_full = weak_mark_full(auth, pb) if auth else missing_mark_full(pb)
    stop = (f"A check that the person is already {_q(pb)} before the move. "
            + (f"The model shows only {_auth_words(model, m, auth)}, which proves less." if auth else "The model shows no check at all."))
    answer = (f"Because the move asks only for {_q(proven or pa)}, which they already have; nothing on it asks for {_q(pb)}."
              if auth else f"Because nothing on the move asks who they are, let alone for {_q(pb)}.")
    out = []
    for i, (mm, tt, _r) in enumerate(_walk_moves(steps, model), 1):
        if tt is t or (tt and tt.get("id") == t["id"] and mm is m):
            out.append(_step_rec(i, _move_text(t, m), _lets(model, m, t), _ev(t), stop, gap,
                                 f"Why can someone without {_q(pb)} get through?", answer, mark, mark_full=mark_full))
        elif tt and mm:
            out.append(_ordinary_step(i, model, mm, tt))
    return {"overall": overall, "steps": out}


def _path_parts(f: dict[str, Any], model: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    parts = []
    for p in f.get("path") or []:
        mid, _, tid = p.partition("#")
        m, t = _machine(model, mid), _transition(model, mid, tid)
        if m and t:
            parts.append((m, t))
    return parts


def _bypass(f: dict[str, Any], model: dict[str, Any], steps: list[dict[str, Any]]) -> dict[str, Any] | None:
    parts = _path_parts(f, model)
    if not parts:
        return None
    (m0, t0), (mz, tz) = parts[0], parts[-1]
    req = _states(mz).get(tz["to"], {}).get("requires")
    if not req:
        return None
    end = _stage(mz, tz["to"])
    auth_all = [a for _, t in parts for a in t.get("auth") or []]
    held = _proven(model, auth_all)
    n = len(parts)
    # Only this path is known: another move into the same stage may well check, so nothing here speaks for the others.
    if auth_all:
        so = (f"So anyone who can pass {_auth_words(model, m0, list(dict.fromkeys(auth_all)))} and send "
              f"`{t0['event']}` reaches {end} without showing they are {_q(req)}.")
        last = (f"This path asks for {_q(held)} at most, which is less than the {_q(req)} the stage needs." if held else
                f"The checks on this path prove who someone is, not that they are {_q(req)}.")
    else:
        so = f"So anyone who can send `{t0['event']}` reaches {end} without showing they are {_q(req)}."
        last = "This is not access left behind from earlier: the path starts from outside, and the model shows it open all the way."
    overall = [
        f"The model shows a way in from outside: {_trigger(t0)}, in {machine_ref(m0)}.",
        (f"It leads straight to {end}, which the model marks as needing {_q(req)}." if n == 1 else
         f"From there, {n} moves lead to {end}, which the model marks as needing {_q(req)}."),
        ("No move on the way records any sign-in or permission check." if not auth_all else
         f"The checks on the way prove at most {_q(held or 'nothing')}."),
        f"Nothing on this path checks for {_q(req)}: the stage says it needs it, but no move on this path asks for it.",
        so,
        last,
    ]
    gap = "weak" if auth_all else "missing"
    mark = weak_mark(auth_all, req) if auth_all else missing_mark(req)
    mark_full = weak_mark_full(auth_all, req) if auth_all else missing_mark_full(req)
    stop = f"A check for {_q(req)} on the way in, or on the move into {end}."
    q = f"Why can they get through without {_q(req)}?"
    a = f"No move on this path asks for {_q(req)}" + (f"; the strongest check proves only {_q(held)}." if held else ".")
    out = []
    for i, (mm, tt, result) in enumerate(_walk_moves(steps, model), 1):
        if result:
            out.append(_step_rec(i, f"The result: someone reaches {end}, which needs {_q(req)}.",
                                 "Every move on this path lets them through: none of them asks for that level.", _ev(tz),
                                 stop, gap, q, a, line=f"The result: reaches {end} without {_q(req)}"))
        elif tt is tz:
            out.append(_step_rec(i, _move_text(tz, mz), _lets(model, mz, tz), _ev(tz), stop, gap, q, a, mark, mark_full=mark_full))
        elif tt and mm:
            out.append(_ordinary_step(i, model, mm, tt, f"A check for {_q(req)} here, at the way in, would also close the path."
                                      if tt.get("entry") else ""))
    return {"overall": overall, "steps": out}


def _taint(f: dict[str, Any], model: dict[str, Any], steps: list[dict[str, Any]]) -> dict[str, Any] | None:
    parts = _path_parts(f, model)
    if not parts:
        return None
    (m0, t0), (mz, tz) = parts[0], parts[-1]
    sink = tz.get("sink") or "risky"
    where = SINK_WORDS.get(sink, f"a risky “{sink}” step")
    overall = [
        f"The model shows data coming in from outside: {_trigger(t0)}, in {machine_ref(m0)}, which it marks as untrusted "
        "(it could be anything someone sends).",
        f"The data travels through {len(parts)} move{'s' if len(parts) > 1 else ''} to {where}, a risky place the model calls "
        f"a {_q(sink)} sink.",
        "No move on the way is marked as cleaning or checking the data, and the last one is not marked as using it safely.",
        f"So whatever is sent can become part of {where}, not just data inside it.",
        "This is a feature that works as built: what is missing is the cleaning step between taking the data in and using it.",
    ]
    stop = f"Cleaning or escaping the data, or a safe way to pass it to {where} that keeps data and command apart."
    q = "Why is this dangerous if the feature works?"
    a = f"Because the data reaches {where} exactly as it was sent, so a crafted value can change what the command does."
    out = []
    for i, (mm, tt, result) in enumerate(_walk_moves(steps, model), 1):
        if result:
            out.append(_step_rec(i, f"The result: untrusted data reaches {where} uncleaned.",
                                 "No step on the way is marked as cleaning it.", _ev(tz), stop, "missing", q, a,
                                 line=f"The result: untrusted data reaches {where} uncleaned"))
        elif tt is tz:
            out.append(_step_rec(i, _move_text(tz, mz), _lets(model, mz, tz), _ev(tz), stop, "missing", q, a,
                                 f"not cleaned before {sink}"))
        elif tt and mm:
            out.append(_ordinary_step(i, model, mm, tt, "Checking or cleaning the data here, as it comes in, would also work."
                                      if tt.get("untrusted_input") else ""))
    return {"overall": overall, "steps": out}


# For the other checks: what should have stopped it, whether that is missing or too weak, the marker beside the
# line, the reader's likely question and its answer, and the sentence that says what the model shows is missing.
# {stage} is the stage the finding is about, {to} the stage the move goes to. The answer reads from the model only.
MECH_SPEC: dict[str, dict[str, str]] = {
    "unguarded-boundary": T(
        need="A check on who is asking and on what they sent, where it comes in.", gap="missing",
        mark="no check on the way in", q="Who can use this?",
        a="Anyone who can reach it: the model records no check on who is asking.",
        missing="It crosses into a part of the system that should be protected, and the model records no check on who "
                "is asking or what they sent.",
        so="So anything sent this way is acted on as if it came from someone trusted."),
    "unhandled-failure": T(
        need="Somewhere for a failure to go: an error stage, a retry or a message.", gap="missing", mark="no way to handle failure",
        q="What happens when this step fails?", a="The model shows nowhere for it to go, so nothing handles it here.",
        missing="The model marks this move as able to fail, and shows no error stage, retry or message for when it does.",
        so="So when it fails, the model does not show what happens next."),
    "retry-not-idempotent": T(
        need="A way to make a repeat harmless, such as a unique key, or no retry.", gap="missing", mark="retry is not safe",
        q="Why is trying again a problem?", a="The model marks the step as not safe to repeat, and shows it is tried again.",
        missing="The model shows this step is tried again after a failure, and marks it as not safe to do twice.",
        so="So a retry after a half-finished try can do part of the work twice."),
    "unguarded-shared-write": T(
        need="A lock or a version check around the save, or one part that is the only one to save.", gap="missing",
        mark="no lock on this save", q="Why does this only go wrong sometimes?",
        a="Only when two runs save at the same moment; the model shows nothing stopping that.",
        missing="The model shows this move saving with no lock, and more than one run or part that can save there.",
        so="So two runs at the same time can overwrite each other's work."),
    "nondeterministic-transition": T(
        need="Conditions that cannot both be true, or a rule for which one wins.", gap="none", mark="another path applies",
        lead="Conditions overlap",
        q="Which one happens?", a="The model does not say: both can apply at once.",
        missing="Another move from the same stage, on the same trigger, has a condition that can be true at the same time.",
        so="So the same situation can lead to two different results."),
    "uncovered-case": T(
        need="A path for that case, or a note that nothing should happen.", gap="missing", mark="no path for this case",
        q="What happens in that case?", a="The model shows no move for it, so it is left where it is.",
        missing="The moves out of this stage have conditions, and none of them covers every case.",
        so="So that case can get stuck here with no message."),
    "dead-end-state": T(
        need="A way out of the stage, or marking it as a proper end.", gap="missing", mark="no way out",
        q="What happens to things that arrive here?", a="They stay: the model shows no move out.",
        missing="The model shows no move leaving {stage}, and it is not marked as an end.",
        so="So anything that arrives there stays there."),
    "wait-without-timeout": T(
        need="A time limit or a way to cancel.", gap="missing", mark="no time limit",
        q="What if what it waits for never comes?", a="Then it waits for ever: the model shows no time limit or cancel.",
        missing="The model shows {stage} waiting, and no move out of it is a time limit or a cancel.",
        so="So if what it waits for never comes, it waits for ever."),
    "unreachable-state": T(
        need="A way in, or removing the stage.", gap="missing", mark="nothing leads here",
        q="How is this stage reached?", a="It is not: the model shows no move into it from where the part starts.",
        missing="The model shows no move that leads to {stage} from where it starts.",
        so="So the work meant to happen there never happens."),
    "error-to-success": T(
        need="A separate ending for failure that the caller can tell apart.", gap="wrong_place", mark="failure ends as success",
        q="How can a failure look like success?", a="The model shows the error stage moving to a normal finish.",
        missing="The model shows the error stage moving on to {to}, which is a normal finish.",
        so="So whoever called it cannot tell a failure from success."),
    "terminal-with-exit": T(
        need="No way out of an end, or not calling the stage an end.", gap="wrong_place", mark="an end with a way out",
        q="Is this really an end?", a="The model marks it as one, yet shows a move out of it.",
        missing="The model marks {stage} as an end, yet shows this move leaving it.",
        so="So work may carry on after it should have stopped."),
    "undeclared-transition": T(
        need="The move listed in the plan, or the code not doing it.", gap="missing", mark="not in the plan",
        q="Who decided this move is allowed?", a="Nobody, as far as the plan shows: the model finds the move in the code, and the plan does not list it.",
        missing="The model saw this move in the code, and the plan for this part does not list it.",
        so="So the plan and the code disagree about what may happen."),
    "declared-not-implemented": T(
        need="Code that does the move, or taking it out of the plan.", gap="missing", mark="no code seen doing this",
        q="Does this move happen?", a="The plan says it can; the model saw no code doing it.",
        missing="The plan lists this move, and the model saw no code doing it.",
        so="So something people rely on may not exist."),
    "unsatisfiable-guard": T(
        need="A condition that can be true.", gap="weak", mark="condition never true",
        q="Can this move ever happen?", a="No: the model's condition on it can never be true.",
        missing="The condition on this move can never be true, by the model's own reading of it.",
        so="So the step behind it never happens."),
    "cannot-finish": T(
        need="An exit: success, failure or a time limit.", gap="missing", mark="no exit from here",
        q="Does it ever stop?", a="Not on its own: the model shows no way from here to a finish or an error.",
        missing="From {stage}, the model shows no way to reach a finish or an error.",
        so="So it can go round for ever."),
    "ui-destructive-unconfirmed": T(
        need="An “are you sure?” step, or a way to undo.", gap="missing", mark="no “are you sure?”",
        q="Can it be undone?", a="The model shows no confirm step and no undo.",
        missing="The model shows this action deleting or destroying something with no confirm step and no undo.",
        so="So one slip loses the person's work."),
    "ui-async-feedback": T(
        need="A sign that it is working, and a clear message if it fails.", gap="missing", mark="no progress or error",
        q="How does the person know it worked?", a="The model shows nothing on screen that tells them.",
        missing="The model shows this action taking time or able to fail, and no screen that shows progress or an error.",
        so="So people cannot tell whether it worked."),
    "ui-dead-end-screen": T(
        need="A way on: try again, go back, close, or a link home.", gap="missing", mark="no way on",
        q="What can the person do here?", a="Nothing that moves them on, as far as the model shows.",
        missing="The model shows no move off the screen {stage}.",
        so="So people who arrive there are stuck."),
    "ui-no-empty-state": T(
        need="A screen for when the list is empty.", gap="missing", mark="no empty-list screen",
        q="What does a new user see?", a="The model shows nothing for an empty list.",
        missing="The model shows {stage} with a list, and nothing for when the list is empty.",
        so="So a new user may see a blank screen."),
}


def _generic(f: dict[str, Any], model: dict[str, Any], steps: list[dict[str, Any]], p: dict[str, str]) -> dict[str, Any]:
    spec = MECH_SPEC.get(f["check"])
    moves = _walk_moves(steps, model)
    problem_i = max((i for i, st in enumerate(steps) if st.get("problem")), default=-1)
    pm, pt, _r = moves[problem_i] if moves and problem_i >= 0 else (None, None, False)
    if pt is None and f.get("path") and problem_i > 0:  # the closing step of a path is about its last move
        pm, pt = moves[problem_i - 1][0], moves[problem_i - 1][1]
    st_id = steps[problem_i].get("state") if problem_i >= 0 else None
    m = pm or _machine(model, f.get("machine"))
    vals = {"stage": _stage(m, st_id) if m and st_id else "this stage", "to": _stage(m, pt["to"]) if pt else "the next stage"}
    if pt and m:
        fact = f"The model shows a move in {machine_ref(m)}: {_move_text(pt, m)}"
        lets = _lets(model, m, pt)
    elif m and st_id:
        s = _states(m).get(st_id, {"id": st_id, "kind": "normal"})
        fact = f"The model shows {_stage(m, st_id)} in {machine_ref(m)}, which is {STATE_KIND_PLAIN.get(s.get('kind'), 'a step along the way')}."
        lets = ""
    else:
        fact = f"The model shows this about {machine_ref(m) if m else 'the project as a whole'}, not about one path."
        lets = ""
    if spec:
        overall = [fact] + ([lets.split(". ")[0].rstrip(".") + "."] if lets else []) + [spec["missing"].format(**vals), spec["so"]]
        need, gap, mark, q, a = spec["need"], spec["gap"], spec["mark"].format(**vals), spec["q"], spec["a"]
        line = f"{spec['lead']}: {mark}" if spec.get("lead") else ""
    else:
        overall = [fact, _plain_text(p["what"]).rstrip(".") + ".", _plain_text(p["why"])]
        need, gap, mark, q, a = "What the check expects: " + _plain_text(p["todo"]), "none", "", "What should change?", _plain_text(p["todo"])
        line = ""
    out = []
    for i, (mm, tt, _result) in enumerate(moves, 1):
        if i - 1 == problem_i:
            if tt and mm:
                out.append(_step_rec(i, _move_text(tt, mm), _lets(model, mm, tt), _ev(tt), need, gap, q, a, mark, line))
            elif m and st_id and st_id in _states(m):  # a step about a stage, not a move
                out.append(_step_rec(i, f"It reaches {_stage(m, st_id)}.", "The model shows: " + state_explain(m, st_id)["what"], _ev(_states(m)[st_id]),
                                     need, gap, q, a, mark, line))
            # a finding about a whole machine or the project has no step of its own: the overall account says it all
        elif tt and mm:
            out.append(_ordinary_step(i, model, mm, tt))
    return {"overall": [s for s in overall if s], "steps": out}


BUILDERS = {"privilege-escalation": _escalation, "auth-bypass-path": _bypass, "taint-to-sink": _taint}


def model_mechanism(f: dict[str, Any], model: dict[str, Any], steps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """How this finding comes about, from what the model records alone: an overall account (3 to 6 sentences) and one
    step per walk step. Never a fact about the code the model does not hold; `source` says so."""
    what = plain_finding(f, model)
    if steps is None:
        steps = walk_for_finding(f, model, what["what"])
    built = BUILDERS[f["check"]](f, model, steps) if f["check"] in BUILDERS else None
    if built is None:
        built = _generic(f, model, steps, what)
    built["source"] = "model"
    return built


def mechanism(f: dict[str, Any], model: dict[str, Any], steps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The mechanism the report shows: the verifier's or explainer's (checked against the code) where there is one,
    its gaps filled step by step from the model; otherwise the model's own. Each step says where it came from."""
    own = model_mechanism(f, model, steps)
    for s in own["steps"]:
        s["source"] = "model"
    got = f.get("verdict_mechanism")
    if not isinstance(got, dict) or not got.get("overall"):
        return own
    src = got.get("source") if got.get("source") in ("verified", "explained") else "verified"
    overall = got["overall"] if isinstance(got["overall"], list) else [x for x in re.split(r"(?<=[.!?])\s+", str(got["overall"])) if x]
    by_step = {s["step"]: dict(s, source=src) for s in got.get("steps", []) if isinstance(s, dict) and isinstance(s.get("step"), int)}
    steps_out = []
    for s in own["steps"]:
        mine = by_step.pop(s["step"], None)
        if mine:
            if mine.get("mark"):
                mine.update(mark_fields(mine["mark"]))
            steps_out.append(mine)
        else:
            steps_out.append(s)
    return {"overall": overall, "steps": steps_out, "source": src, "by": got.get("by", "")}


def mechanism_text(mech: dict[str, Any]) -> list[str]:
    """Every sentence a mechanism shows, in order (for the words a reader may want explained)."""
    out = list(mech.get("overall", []))
    for s in mech.get("steps", []):
        out += [s.get("happens", ""), s.get("lets", ""), s.get("stop", ""), s.get("question", ""), s.get("answer", "")]
    return [x for x in out if x]
