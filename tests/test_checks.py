"""Unit tests for each check, on tiny hand-built models."""

import unittest

from helpers import machine, model
from smlib.checks import analyse, guards_overlap, run_checks, satisfiable
from smlib.model import build_events


def ids(findings, check):
    return [f for f in findings if f["check"] == check]


class GuardTests(unittest.TestCase):
    def test_overlapping_numeric_bounds(self):
        self.assertTrue(satisfiable([{"var": "x", "op": ">", "value": 100}, {"var": "x", "op": ">=", "value": 50}]))

    def test_disjoint_numeric_bounds(self):
        self.assertFalse(satisfiable([{"var": "x", "op": "<", "value": 0.3}, {"var": "x", "op": ">=", "value": 0.3}]))

    def test_equal_bounds_strict(self):
        self.assertFalse(satisfiable([{"var": "x", "op": ">", "value": 5}, {"var": "x", "op": "<", "value": 5}]))
        self.assertTrue(satisfiable([{"var": "x", "op": ">=", "value": 5}, {"var": "x", "op": "<=", "value": 5}]))

    def test_equality_conflicts(self):
        self.assertFalse(satisfiable([{"var": "s", "op": "==", "value": "a"}, {"var": "s", "op": "==", "value": "b"}]))
        self.assertFalse(satisfiable([{"var": "s", "op": "==", "value": "a"}, {"var": "s", "op": "!=", "value": "a"}]))
        self.assertFalse(satisfiable([{"var": "s", "op": "in", "value": ["a", "b"]}, {"var": "s", "op": "not in", "value": ["a", "b"]}]))
        self.assertTrue(satisfiable([{"var": "s", "op": "in", "value": ["a", "b"]}, {"var": "s", "op": "!=", "value": "a"}]))

    def test_equality_against_bounds(self):
        self.assertFalse(satisfiable([{"var": "n", "op": "==", "value": 3}, {"var": "n", "op": ">", "value": 5}]))

    def test_different_vars_independent(self):
        self.assertTrue(satisfiable([{"var": "a", "op": "==", "value": 1}, {"var": "b", "op": "==", "value": 2}]))

    def test_guard_overlap_levels(self):
        self.assertEqual(guards_overlap({}, {}), "definite")
        self.assertEqual(guards_overlap({"guard": "x"}, {"guard": "x"}), "definite")
        self.assertEqual(guards_overlap({}, {"guard": "x"}), "likely")
        self.assertIsNone(guards_overlap({"guard": "x"}, {"guard": "y"}))


class StructureChecks(unittest.TestCase):
    def test_unreachable_and_dead_end(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, "b", "c", {"id": "z", "kind": "terminal"}],
                    [{"from": "a", "event": "go", "to": "b"}, {"from": "c", "event": "go", "to": "z"}])
        f = run_checks(model(m))
        self.assertEqual(sorted(x["subject"] for x in ids(f, "unreachable-state")), ["c", "z"])
        self.assertEqual([x["subject"] for x in ids(f, "dead-end-state")], ["b"])

    def test_dead_end_skips_unreachable_and_terminal(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, {"id": "t", "kind": "terminal"}, "orphan"],
                    [{"from": "a", "event": "go", "to": "t"}])
        f = run_checks(model(m))
        self.assertEqual(ids(f, "dead-end-state"), [])

    def test_star_transitions_count_as_exits(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, "b", {"id": "x", "kind": "terminal"}],
                    [{"from": "a", "event": "go", "to": "b"}, {"from": "*", "event": "cancel", "to": "x"}])
        self.assertEqual(ids(run_checks(model(m)), "dead-end-state"), [])

    def test_no_initial(self):
        m = machine("m", ["a", "b"], [{"from": "a", "event": "go", "to": "b"}])
        self.assertEqual(len(ids(run_checks(model(m)), "no-initial-state")), 1)

    def test_terminal_with_exit(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, {"id": "t", "kind": "terminal"}],
                    [{"from": "a", "event": "go", "to": "t"}, {"from": "t", "event": "reopen", "to": "a"}])
        self.assertEqual(len(ids(run_checks(model(m)), "terminal-with-exit")), 1)

    def test_cannot_finish_loop(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, "b", {"id": "t", "kind": "terminal"}],
                    [{"from": "a", "event": "x", "to": "b"}, {"from": "b", "event": "y", "to": "a"}])
        self.assertEqual(len(ids(run_checks(model(m)), "cannot-finish")), 1)

    def test_long_lived_loop_is_fine(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, "b", {"id": "t", "kind": "terminal"}],
                    [{"from": "a", "event": "x", "to": "b"}, {"from": "b", "event": "y", "to": "a"}], long_lived=True)
        self.assertEqual(ids(run_checks(model(m)), "cannot-finish"), [])

    def test_wait_without_timeout(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, {"id": "w", "kind": "wait"}, {"id": "t", "kind": "terminal"}],
                    [{"from": "a", "event": "x", "to": "w"}, {"from": "w", "event": "reply", "to": "t"}])
        self.assertEqual(len(ids(run_checks(model(m)), "wait-without-timeout")), 1)
        m["transitions"].append({"id": "to", "from": "w", "event": "timeout", "to": "t", "sources": ["observed"], "evidence": []})
        self.assertEqual(ids(run_checks(model(m)), "wait-without-timeout"), [])


class ParadoxChecks(unittest.TestCase):
    def test_nondeterministic_definite(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, "b", "c"], [
            {"id": "t1", "from": "a", "event": "e", "to": "b", "guard_expr": [{"var": "x", "op": ">", "value": 1}]},
            {"id": "t2", "from": "a", "event": "e", "to": "c", "guard_expr": [{"var": "x", "op": ">", "value": 2}]},
        ])
        f = ids(run_checks(model(m)), "nondeterministic-transition")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["severity"], "high")

    def test_exclusive_guards_are_fine(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, "b", "c"], [
            {"id": "t1", "from": "a", "event": "e", "to": "b", "guard_expr": [{"var": "x", "op": "<", "value": 1}]},
            {"id": "t2", "from": "a", "event": "e", "to": "c", "guard_expr": [{"var": "x", "op": ">=", "value": 1}]},
        ])
        self.assertEqual(ids(run_checks(model(m)), "nondeterministic-transition"), [])

    def test_unsatisfiable_guard(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, "b"], [
            {"id": "t", "from": "a", "event": "e", "to": "b",
             "guard_expr": [{"var": "x", "op": ">", "value": 5}, {"var": "x", "op": "<", "value": 2}]}])
        self.assertEqual(len(ids(run_checks(model(m)), "unsatisfiable-guard")), 1)

    def test_declared_versus_observed(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, "b", "c"], [
            {"id": "ab", "from": "a", "event": "go", "to": "b", "sources": ["declared", "observed"]},
            {"id": "bc", "from": "b", "event": "next", "to": "c", "sources": ["declared"]},
            {"id": "ac", "from": "a", "event": "skip", "to": "c", "sources": ["observed"]},
        ], layer="workflow", kind="entity")
        f = run_checks(model(m))
        self.assertEqual([x["subject"] for x in ids(f, "undeclared-transition")], ["ac"])
        self.assertEqual([x["subject"] for x in ids(f, "declared-not-implemented")], ["bc"])


class LinkAndErrorChecks(unittest.TestCase):
    def test_orphan_events(self):
        a = machine("a", [{"id": "s", "kind": "initial"}, {"id": "t", "kind": "terminal"}], [
            {"from": "s", "event": "go", "to": "t", "emits": [{"event": "lost", "channel": "queue"}]}])
        b = machine("b", [{"id": "s", "kind": "initial"}, {"id": "t", "kind": "terminal"}], [
            {"from": "s", "event": "never", "channel": "queue", "to": "t"}])
        mdl = model(a, b)
        mdl["events"] = build_events(mdl["machines"])
        f = run_checks(mdl)
        self.assertEqual([x["subject"] for x in ids(f, "orphan-emit")], ["queue:lost"])
        self.assertEqual([x["subject"] for x in ids(f, "orphan-consume")], ["queue:never"])

    def test_entry_consumer_is_not_orphan(self):
        b = machine("b", [{"id": "s", "kind": "initial"}, {"id": "t", "kind": "terminal"}], [
            {"from": "s", "event": "outside", "channel": "queue", "to": "t", "entry": True}])
        mdl = model(b)
        mdl["events"] = build_events(mdl["machines"])
        self.assertEqual(ids(run_checks(mdl), "orphan-consume"), [])

    def test_unhandled_failure_and_handled(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, {"id": "b", "kind": "terminal"}, {"id": "e", "kind": "error"}],
                    [{"id": "go", "from": "a", "event": "go", "to": "b", "can_fail": True}], kind="job")
        self.assertEqual(len(ids(run_checks(model(m)), "unhandled-failure")), 1)
        m["transitions"][0]["failure_to"] = "e"
        self.assertEqual(ids(run_checks(model(m)), "unhandled-failure"), [])

    def test_propagated_failures_and_plain_functions_are_quiet(self):
        def one(kind, **t):
            return machine("m", [{"id": "a", "kind": "initial"}, {"id": "b", "kind": "terminal"}],
                           [dict({"id": "go", "from": "a", "event": "go", "to": "b", "can_fail": True}, **t)], kind=kind)
        self.assertEqual(ids(run_checks(model(one("job", propagates=True))), "unhandled-failure"), [])
        self.assertEqual(ids(run_checks(model(one("function"))), "unhandled-failure"), [])
        # An entry point has no caller to raise to.
        self.assertEqual(len(ids(run_checks(model(one("function", entry=True))), "unhandled-failure")), 1)

    def test_failure_exit_must_leave_the_from_state(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, "b", {"id": "c", "kind": "terminal"}, {"id": "e", "kind": "error"}],
                    [{"id": "go", "from": "a", "event": "go", "to": "b", "can_fail": True},
                     {"id": "next", "from": "b", "event": "next", "to": "c"},
                     {"id": "later_fail", "from": "b", "event": "failed", "to": "e"}], kind="job")
        # A failure exit from b does not handle go failing while still in a.
        self.assertEqual(len(ids(run_checks(model(m)), "unhandled-failure")), 1)
        m["transitions"].append({"id": "go_fail", "from": "a", "event": "go_failed", "to": "e", "sources": ["observed"], "evidence": []})
        self.assertEqual(ids(run_checks(model(m)), "unhandled-failure"), [])

    def test_quiet_rules_for_calls_cli_and_unguarded_branches(self):
        a = machine("a", [{"id": "s", "kind": "initial"}, {"id": "t", "kind": "terminal"}],
                    [{"id": "go", "from": "s", "event": "go", "to": "t", "emits": [{"event": "helper.f", "channel": "call"}]}])
        mdl = model(a)
        mdl["events"] = build_events(mdl["machines"])
        self.assertEqual(ids(run_checks(mdl), "orphan-emit"), [])
        b = machine("b", [{"id": "s", "kind": "initial", "trust": "op"}, {"id": "t", "kind": "terminal", "trust": "tool"}],
                    [{"id": "run", "from": "s", "event": "run", "channel": "cli", "to": "t", "entry": True}])
        self.assertEqual(ids(run_checks(model(b)), "unguarded-boundary"), [])
        c = machine("c", [{"id": "s", "kind": "initial"}, {"id": "x", "kind": "terminal"}, {"id": "y", "kind": "terminal"}],
                    [{"id": "p", "from": "s", "event": "v", "to": "x"}, {"id": "q", "from": "s", "event": "v", "to": "y"}])
        f = ids(run_checks(model(c)), "nondeterministic-transition")
        self.assertEqual([x["severity"] for x in f], ["low"])

    def test_retry_idempotency(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, {"id": "b", "kind": "terminal"}],
                    [{"id": "go", "from": "a", "event": "go", "to": "b", "retries": True, "idempotent": False}])
        self.assertEqual(ids(run_checks(model(m)), "retry-not-idempotent")[0]["severity"], "high")
        m["transitions"][0]["idempotent"] = True
        self.assertEqual(ids(run_checks(model(m)), "retry-not-idempotent"), [])

    def test_shared_write(self):
        a = machine("a", [{"id": "s", "kind": "initial"}, "t"], [{"from": "s", "event": "w", "to": "t", "writes": ["db:x"]}])
        b = machine("b", [{"id": "s", "kind": "initial"}, "t"], [{"from": "s", "event": "w", "to": "t", "writes": ["db:x"]}])
        self.assertEqual(len(ids(run_checks(model(a, b)), "unguarded-shared-write")), 1)
        b["transitions"][0]["locked"] = True
        a["transitions"][0]["locked"] = True
        self.assertEqual(ids(run_checks(model(a, b)), "unguarded-shared-write"), [])


class SecurityChecks(unittest.TestCase):
    def session(self, auth):
        return machine("s", [{"id": "anon", "kind": "initial", "privilege": "anonymous"},
                             {"id": "usr", "kind": "normal", "privilege": "user"},
                             {"id": "adm", "kind": "normal", "privilege": "admin"}],
                       [{"id": "up", "from": "usr", "event": "elevate", "to": "adm", "auth": auth},
                        {"id": "in", "from": "anon", "event": "login", "to": "usr", "auth": ["password"]}],
                       layer="security", kind="session", long_lived=True)

    def test_escalation_without_enough_auth(self):
        # An identity check proves only the lowest signed-in rank; csrf proves nothing.
        for auth in ([], ["user"], ["mfa"], ["password", "csrf"], ["csrf"], ["rate_limit"]):
            f = ids(run_checks(model(self.session(auth))), "privilege-escalation")
            self.assertEqual([x["subject"] for x in f], ["usr:up"], auth)

    def test_escalation_with_admin_check(self):
        for auth in (["admin"], ["mfa", "admin"]):
            self.assertEqual(ids(run_checks(model(self.session(auth))), "privilege-escalation"), [], auth)

    def test_login_with_password_is_not_escalation(self):
        f = ids(run_checks(model(self.session(["admin"]))), "privilege-escalation")
        self.assertFalse([x for x in f if x["subject"] == "anon:in"])

    def test_auth_bypass_path(self):
        m = machine("r", [{"id": "o", "kind": "initial"}, "mid", {"id": "p", "kind": "normal", "requires": "admin"}],
                    [{"id": "enter", "from": "o", "event": "GET /x", "channel": "http", "to": "mid", "entry": True},
                     {"id": "go", "from": "mid", "event": "go", "to": "p"}], layer="security")
        self.assertEqual(len(ids(run_checks(model(m)), "auth-bypass-path")), 1)
        m["transitions"][1]["auth"] = ["admin"]
        self.assertEqual(ids(run_checks(model(m)), "auth-bypass-path"), [])

    def test_auth_bypass_weak_auth_does_not_stop_search(self):
        m = machine("r", [{"id": "o", "kind": "initial"}, "mid", {"id": "p", "kind": "normal", "requires": "admin"}],
                    [{"id": "enter", "from": "o", "event": "GET /x", "channel": "http", "to": "mid", "entry": True, "auth": ["user"]},
                     {"id": "go", "from": "mid", "event": "go", "to": "p", "auth": ["csrf"]}], layer="security")
        f = ids(run_checks(model(m)), "auth-bypass-path")
        self.assertEqual(len(f), 1)
        self.assertIn("`user`", f[0]["message"])
        # Admin proven at the entry carries along the path.
        m["transitions"][0]["auth"] = ["admin"]
        self.assertEqual(ids(run_checks(model(m)), "auth-bypass-path"), [])

    def test_taint_across_machines_and_sanitiser(self):
        a = machine("a", [{"id": "s", "kind": "initial"}, {"id": "t", "kind": "terminal"}], [
            {"id": "in", "from": "s", "event": "req", "to": "t", "untrusted_input": True,
             "emits": [{"event": "job", "channel": "queue"}]}])
        b = machine("b", [{"id": "s", "kind": "initial"}, "q", {"id": "t", "kind": "terminal"}], [
            {"id": "take", "from": "s", "event": "job", "channel": "queue", "to": "q"},
            {"id": "sql", "from": "q", "event": "run", "to": "t", "sink": "sql"}])
        mdl = model(a, b)
        mdl["events"] = build_events(mdl["machines"])
        f = ids(run_checks(mdl), "taint-to-sink")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["severity"], "critical")
        self.assertEqual(f[0]["path"], ["a#in", "b#take", "b#sql"])
        b["transitions"][0]["sanitises"] = True
        self.assertEqual(ids(run_checks(mdl), "taint-to-sink"), [])

    def test_boundary(self):
        m = machine("m", [{"id": "a", "kind": "initial", "trust": "public"}, {"id": "b", "kind": "normal", "trust": "internal"}],
                    [{"id": "x", "from": "a", "event": "go", "to": "b"}])
        self.assertEqual(len(ids(run_checks(model(m)), "unguarded-boundary")), 1)


class VerdictCarryOver(unittest.TestCase):
    def test_verdicts_survive_and_fixes_reopen_or_resolve(self):
        m = machine("m", [{"id": "a", "kind": "initial"}, "b"], [{"from": "a", "event": "go", "to": "b"}])
        mdl = model(m)
        analyse(mdl)
        dead = ids(mdl["findings"], "dead-end-state")[0]
        dead["status"] = "confirmed"
        analyse(mdl)
        self.assertEqual(ids(mdl["findings"], "dead-end-state")[0]["status"], "confirmed")
        ids(mdl["findings"], "dead-end-state")[0]["status"] = "fixed"
        analyse(mdl)
        self.assertEqual(ids(mdl["findings"], "dead-end-state")[0]["status"], "reopened")
        m["states"][1]["kind"] = "terminal"
        analyse(mdl)
        self.assertEqual(ids(mdl["findings"], "dead-end-state")[0]["status"], "resolved")


if __name__ == "__main__":
    unittest.main()
