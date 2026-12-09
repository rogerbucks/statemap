"""Full condition logic: guard_expr as a tree of all / any / not over comparisons and opaque calls."""
from __future__ import annotations

import unittest

from helpers import machine, model
from smlib import logic, plain, render
from smlib.checks import guard_overlap_detail, guards_overlap, run_checks, satisfiable
from smlib.validate import check_fragment


def t(var, op, value):
    return {"var": var, "op": op, "value": value}


def call(text):
    return {"call": text}


class Shapes(unittest.TestCase):
    files = {"a.py": {"lines": 10, "sha256": "0" * 64}}

    def frag(self, expr):
        m = {"id": "a:m", "layer": "code", "kind": "function", "initial": ["s"],
             "states": [{"id": "s", "kind": "initial", "label": "where it begins"}, {"id": "e", "kind": "terminal", "label": "all done"}],
             "transitions": [{"from": "s", "to": "e", "event": "go", "label": "when it is told", "guard_expr": expr, "source": "observed",
                              "confidence": "high", "evidence": [{"file": "a.py", "line": 3}]}]}
        return {"schema": "statemap.fragment/1", "file": "a.py", "sha256": "0" * 64, "machines": [m]}

    def test_the_old_flat_list_and_every_new_form_load(self):
        for expr in ([t("x", ">", 1), t("y", "==", "a")],
                     t("x", ">", 1),
                     {"all": [t("x", ">", 1), {"any": [t("y", "in", ["a", "b"]), call("is_admin(user)")]}]},
                     {"not": {"any": [t("x", "<", 0), {"not": call("ready()")}]}},
                     []):
            errors, _ = check_fragment(self.frag(expr), self.files)
            self.assertEqual(errors, [], expr)

    def test_a_malformed_tree_is_refused_with_where(self):
        bad = [({"all": t("x", ">", 1)}, "all must be a list"), ({"or": []}, "not a condition"), (t("x", "~", 1), "op"),
               (t("x", "in", 3), "needs a list"), ({"call": ""}, "call"), ({"not": [1]}, "list or an object"), ("x > 1", "expected array/object")]
        for expr, word in bad:
            errors, _ = check_fragment(self.frag(expr), self.files)
            self.assertTrue(any(word in e for e in errors), (expr, errors))

    def test_nesting_has_a_depth_limit_not_a_crash(self):
        deep = t("x", ">", 1)
        for _ in range(40):
            deep = {"not": deep}
        errors, _ = check_fragment(self.frag(deep), self.files)
        self.assertTrue(any("deeper" in e for e in errors))
        self.assertEqual(logic.solve(deep)[0], logic.UNKNOWN)  # too deep to expand: undecided, not an answer


class Operators(unittest.TestCase):
    def test_each_operator_is_decided_both_ways(self):
        cases = [
            ([t("x", "==", 1), t("x", "==", 2)], False), ([t("x", "==", 1), t("x", "==", 1)], True),
            ([t("x", "!=", 1), t("x", "==", 1)], False), ([t("x", "!=", 1), t("x", "==", 2)], True),
            ([t("x", "<", 3), t("x", ">", 3)], False), ([t("x", "<", 3), t("x", ">", 2)], True),
            ([t("x", "<=", 3), t("x", ">=", 3)], True), ([t("x", "<", 3), t("x", ">=", 3)], False),
            ([t("x", ">", 3), t("x", "<=", 3)], False), ([t("x", ">=", 4), t("x", "<=", 3)], False),
            ([t("x", "in", ["a", "b"]), t("x", "==", "c")], False), ([t("x", "in", ["a", "b"]), t("x", "==", "b")], True),
            ([t("x", "not in", ["a"]), t("x", "==", "a")], False), ([t("x", "not in", ["a"]), t("x", "==", "b")], True),
        ]
        for terms, ok in cases:
            self.assertEqual(satisfiable(terms), ok, terms)
            self.assertEqual(logic.solve({"all": terms})[0], logic.SAT if ok else logic.UNSAT, terms)

    def test_not_flips_every_operator(self):
        for op in logic.OPS:
            val = ["a", "b"] if "in" in op else 5
            pos = logic.solve({"all": [t("x", op, val), {"not": t("x", op, val)}]})[0]
            self.assertEqual(pos, logic.UNSAT, op)  # a thing and its opposite never hold together
        self.assertEqual(logic.solve({"not": {"not": t("x", ">", 1)}})[0], logic.SAT)

    def test_de_morgan_nesting(self):
        # not (a or b) is not-a and not-b
        expr = {"all": [{"not": {"any": [t("x", ">", 5), t("y", "==", "a")]}}, t("x", ">", 6)]}
        self.assertEqual(logic.solve(expr)[0], logic.UNSAT)
        expr = {"all": [{"not": {"all": [t("x", ">", 5), t("y", "==", "a")]}}, t("x", ">", 6)]}
        verdict, wit = logic.solve(expr)
        self.assertEqual(verdict, logic.SAT)
        self.assertIn("y", wit)  # y must not be "a"

    def test_the_example_really_satisfies_the_condition(self):
        wit = logic.solve({"all": [t("total", ">", 100), t("region", "==", "EU"), t("n", "<=", 2), t("n", ">", 0)]})[1]
        self.assertGreater(wit["total"], 100)
        self.assertEqual(wit["region"], "EU")
        self.assertIn(wit["n"], (1, 2))
        self.assertIn("region = EU", logic.example_text(wit))

    def test_opaque_calls_are_free_values_that_cannot_contradict_themselves(self):
        c = call("is_admin(user)")
        self.assertEqual(logic.solve(c)[0], logic.SAT)
        self.assertEqual(logic.solve({"all": [c, {"not": c}]})[0], logic.UNSAT)
        self.assertEqual(logic.solve({"any": [c, {"not": c}]})[0], logic.SAT)
        verdict, wit = logic.solve({"all": [c, t("x", ">", 1), {"not": call("banned(user)")}]})
        self.assertEqual(verdict, logic.SAT)
        self.assertIn("is_admin(user) is true", logic.example_text(wit))
        self.assertIn("banned(user) is false", logic.example_text(wit))
        # the rest of the tree is still reasoned about around an unknown call
        self.assertEqual(logic.solve({"all": [c, t("x", ">", 5), t("x", "<", 2)]})[0], logic.UNSAT)

    def test_what_cannot_be_decided_says_so(self):
        self.assertEqual(logic.solve(t("d", "<", "2024-01-01"))[0], logic.UNKNOWN)  # an order test on text
        big = {"all": [{"any": [t("a", "==", i) for i in range(20)]} for _ in range(3)]}  # 8000 branches
        self.assertEqual(logic.solve(big)[0], logic.UNKNOWN)
        self.assertEqual(logic.solve({"all": [t("x", "==", 1), t("x", "==", 2), t("d", "<", "b")]})[0], logic.UNSAT)  # a proved clash still wins


class Overlap(unittest.TestCase):
    def moves(self, ga, gb):
        return machine("m", [{"id": "a", "kind": "initial"}, "b", "c"], [
            {"id": "t1", "from": "a", "event": "go", "to": "b", "guard": "g1", "guard_expr": ga, "evidence": [{"file": "f.py", "line": 1}]},
            {"id": "t2", "from": "a", "event": "go", "to": "c", "guard": "g2", "guard_expr": gb, "evidence": [{"file": "f.py", "line": 2}]}])

    def found(self, m):
        return [f for f in run_checks(model(m)) if f["check"] == "nondeterministic-transition"]

    def test_an_or_overlap_the_flat_list_could_not_express_is_found_with_an_example(self):
        m = self.moves({"any": [t("total", ">", 100), t("region", "==", "EU")]},
                       {"all": [t("total", "<", 50), t("region", "==", "EU")]})
        found = self.found(m)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["severity"], "high")
        self.assertIn("region = EU", found[0]["message"])
        self.assertEqual(guards_overlap(*m["transitions"]), "definite")

    def test_an_overlap_through_a_not_and_a_call(self):
        m = self.moves({"not": call("is_admin(user)")}, {"any": [t("x", ">", 1), call("owns(doc)")]})
        self.assertEqual(len(self.found(m)), 1)

    def test_exclusive_conditions_are_ruled_out(self):
        c = call("is_vip(user)")
        m = self.moves({"any": [t("total", ">", 100), c]}, {"all": [t("total", "<=", 100), {"not": c}]})
        self.assertEqual(self.found(m), [])
        self.assertIsNone(guards_overlap(*m["transitions"]))
        m = self.moves({"any": [t("s", "==", "a"), t("s", "==", "b")]}, {"not": {"any": [t("s", "==", "a"), t("s", "==", "b")]}})
        self.assertEqual(self.found(m), [])

    def test_a_tree_too_big_or_too_odd_is_undecided_and_goes_to_a_verifier_never_no_overlap(self):
        odd = self.moves(t("when", "<", "noon"), t("when", ">=", "noon"))
        self.assertEqual(guard_overlap_detail(*odd["transitions"])[0], "undecided")
        found = self.found(odd)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["severity"], "low")
        self.assertIn("could not be shown to be exclusive", found[0]["message"])
        big = {"all": [{"any": [t("a", "==", i) for i in range(20)]} for _ in range(3)]}
        self.assertEqual(len(self.found(self.moves(big, t("z", "==", 1)))), 1)

    def test_the_old_flat_form_still_behaves_as_before(self):
        m = self.moves([t("x", ">", 100)], [t("x", ">=", 50)])
        self.assertEqual(guards_overlap(*m["transitions"]), "definite")
        m = self.moves([t("x", "<", 0.3)], [t("x", ">=", 0.3)])
        self.assertIsNone(guards_overlap(*m["transitions"]))


class NeverASilentNo(Overlap):
    def test_a_tree_against_guard_text_only_is_undecided_not_no_overlap(self):
        m = self.moves([t("x", ">", 1)], None)
        del m["transitions"][1]["guard_expr"]
        m["transitions"][1]["guard"] = "is_ok(x)"
        self.assertEqual(guard_overlap_detail(*m["transitions"])[0], "undecided")
        self.assertEqual(len(self.found(m)), 1)

    def test_two_inferred_moves_with_an_undecidable_tree_are_still_reported(self):
        m = self.moves(t("when", "<", "noon"), t("when", ">=", "noon"))
        for tr in m["transitions"]:
            tr["sources"] = ["inferred"]
        self.assertEqual(len(self.found(m)), 1)

    def test_not_a_number_or_infinity_is_refused_and_never_crashes_the_solver(self):
        for bad in (float("nan"), float("inf")):
            self.assertTrue(logic.tree_errors(t("x", ">", bad)))
            self.assertEqual(logic.solve({"all": [t("x", "<", bad), t("x", ">", 0)]})[0], logic.UNKNOWN)

    def test_true_false_mixed_with_numbers_is_undecided_not_a_wrong_overlap(self):
        self.assertEqual(logic.solve({"all": [t("x", "!=", True), t("x", ">=", 1), t("x", "<=", 1)]})[0], logic.UNKNOWN)

    def test_a_yes_no_switch_with_both_answers_is_not_noted_and_true_is_written_as_true(self):
        m = DeadAndUncovered().pair(t("held", "==", True), t("held", "==", False))
        self.assertEqual([f for f in run_checks(model(m)) if f["check"] == "uncovered-case"], [])
        self.assertEqual(logic.example_text({"flag": True}), "flag = true")

    def test_every_sat_example_satisfies_the_condition(self):
        import itertools
        import random
        rng = random.Random(7)

        def rand(depth=0):
            r = rng.random()
            if depth > 2 or r < 0.45:
                return t(rng.choice("xy"), rng.choice(logic.OPS), rng.choice([1, 2, 3])) if rng.random() < 0.8 else call(rng.choice(["f()", "g()"]))
            kind = rng.choice(["all", "any", "not"])
            return {"not": rand(depth + 1)} if kind == "not" else {kind: [rand(depth + 1) for _ in range(rng.randint(1, 3))]}

        def fix(n):  # in / not in need lists
            if isinstance(n, dict) and "op" in n and n["op"] in ("in", "not in"):
                n["value"] = [n["value"], n["value"] + 1]
            elif isinstance(n, dict):
                for k in ("all", "any"):
                    for c in n.get(k, []):
                        fix(c)
                if "not" in n:
                    fix(n["not"])
            return n

        def holds(n, env):
            if isinstance(n, list):
                n = {"all": n}
            if "op" in n:
                a, b = env[n["var"]], n["value"]
                op = n["op"]
                return (a == b if op == "==" else a != b if op == "!=" else a < b if op == "<" else a <= b if op == "<=" else
                        a > b if op == ">" else a >= b if op == ">=" else a in b if op == "in" else a not in b)
            if "call" in n:
                return env["\1" + n["call"]]
            if "not" in n:
                return not holds(n["not"], env)
            return all(holds(c, env) for c in n["all"]) if "all" in n else any(holds(c, env) for c in n["any"])

        checked = 0
        for _ in range(400):
            expr = fix(rand())
            verdict, wit = logic.solve(expr)
            if verdict == logic.SAT:
                env = {"x": 0, "y": 0, "\1f()": False, "\1g()": False}
                for k, v in wit.items():
                    if isinstance(v, dict):
                        v = "other"
                    env[k] = v
                if all(isinstance(v, (int, float, bool)) for v in env.values()):
                    self.assertTrue(holds(expr, env), (expr, wit))
                    checked += 1
            elif verdict == logic.UNSAT:
                for x, y, f, g in itertools.product(range(-1, 6), range(-1, 6), (False, True), (False, True)):
                    self.assertFalse(holds(expr, {"x": x, "y": y, "\1f()": f, "\1g()": g}), expr)
        self.assertGreater(checked, 40)


class DeadAndUncovered(unittest.TestCase):
    def one(self, expr):
        return machine("m", [{"id": "a", "kind": "initial"}, "b"],
                       [{"id": "t", "from": "a", "event": "e", "to": "b", "guard_expr": expr, "evidence": [{"file": "f.py", "line": 1}]}])

    def test_a_dead_branch_inside_a_tree_is_found(self):
        dead = {"all": [t("x", ">", 5), {"any": [t("x", "<", 2), {"all": [t("x", "==", 3), call("ok()")]}]}]}
        self.assertEqual(len([f for f in run_checks(model(self.one(dead))) if f["check"] == "unsatisfiable-guard"]), 1)
        live = {"all": [t("x", ">", 5), {"any": [t("x", "<", 2), t("x", "==", 9)]}]}
        self.assertEqual([f for f in run_checks(model(self.one(live))) if f["check"] == "unsatisfiable-guard"], [])
        odd = t("d", "<", "noon")  # undecided is not called dead
        self.assertEqual([f for f in run_checks(model(self.one(odd))) if f["check"] == "unsatisfiable-guard"], [])

    def pair(self, ga, gb):
        return machine("m", [{"id": "a", "kind": "initial"}, "b", "c"], [
            {"id": "t1", "from": "a", "event": "go", "to": "b", "guard_expr": ga, "evidence": [{"file": "f.py", "line": 1}]},
            {"id": "t2", "from": "a", "event": "go", "to": "c", "guard_expr": gb, "evidence": [{"file": "f.py", "line": 2}]}])

    def notes(self, m):
        return [f for f in run_checks(model(m)) if f["check"] == "uncovered-case"]

    def test_a_case_no_move_covers_is_noted_with_an_example(self):
        found = self.notes(self.pair(t("region", "==", "EU"), t("region", "==", "US")))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["severity"], "info")
        self.assertIn("region is anything but EU, US", found[0]["message"])
        found = self.notes(self.pair({"all": [t("x", "<", 10), call("ok()")]}, {"all": [t("x", ">=", 10), call("ok()")]}))
        self.assertEqual(len(found), 1)  # the call being false is a case nothing handles

    def test_a_covered_case_and_an_undecidable_one_are_not_noted(self):
        self.assertEqual(self.notes(self.pair(t("x", "<", 10), t("x", ">=", 10))), [])
        c = call("ok()")
        self.assertEqual(self.notes(self.pair(c, {"not": c})), [])
        self.assertEqual(self.notes(self.pair(t("d", "<", "b"), t("d", ">=", "b"))), [])  # cannot decide: no note either way
        self.assertEqual(self.notes(self.pair(t("n", "==", 0), t("n", ">", 0))), [])  # only open at the far end of a count

    def test_it_needs_every_move_written_as_a_tree(self):
        m = self.pair(t("region", "==", "EU"), None)
        del m["transitions"][1]["guard_expr"]
        self.assertEqual(self.notes(m), [])


class ReportShape(unittest.TestCase):
    def test_a_tree_is_a_nested_folding_list_and_a_flat_and_keeps_the_simple_list(self):
        tree = {"all": [t("total", ">", 100), {"any": [t("region", "==", "EU"), call("is_vip(user)")]}, {"not": t("held", "==", True)}]}
        html_ = render.cond_block({"guard_expr": tree, "guard": "g"}, 3)
        self.assertIn("<details open", html_)
        self.assertIn("All of these:", html_)
        self.assertIn("Any one of these:", html_)
        self.assertIn("Not:", html_)
        self.assertIn('data-code="is_vip(user)"', html_)
        self.assertIn('data-code="region == &quot;EU&quot;"', html_)
        flat = render.cond_block({"guard_expr": [t("a", "==", 1), t("b", ">", 2)]}, 1)
        self.assertIn("All of these must be true:", flat)
        self.assertNotIn("<details", flat)

    def test_a_condition_is_also_one_plain_line(self):
        node = plain.cond_node({"any": [t("a", "==", 1), {"all": [t("b", ">", 2), {"not": call("x()")}]}]})
        self.assertEqual(plain.cond_text(node), "a is 1 or (b is more than 2 and not (x() is true))")
        self.assertEqual(plain.condition_list({"guard_expr": {"any": [t("a", "==", 1), t("b", "==", 2)]}}), ["a is 1 or b is 2"])

    def test_clicking_a_condition_shows_its_code_and_evidence_and_it_works_without_scripting(self):
        js = render.JS
        self.assertIn("function explainCond", js)
        self.assertIn("How the code says it", js)
        self.assertIn("Where the code does this", js)
        self.assertIn("cnd[data-code]", js)
        self.assertIn("<summary>", render.cond_block({"guard_expr": {"any": [t("a", "==", 1)]}}, 1))  # folds with no script

    def test_the_overlap_finding_carries_a_worked_example_in_plain_words(self):
        m = Overlap().moves({"any": [t("total", ">", 100), t("region", "==", "EU")]}, {"all": [t("total", "<", 50), t("region", "==", "EU")]})
        mod = model(m)
        f = next(f for f in run_checks(mod) if f["check"] == "nondeterministic-transition")
        text = plain.plain_finding(f, mod)
        self.assertIn("For example, when", text["why"])
        self.assertIn("region = EU", text["why"])


if __name__ == "__main__":
    unittest.main()
