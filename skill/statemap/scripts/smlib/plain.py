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
}
