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

    def test_null_is_a_value_a_variable_can_have(self):
        # live run 4: null was mistaken for "nothing fits", so every `x == null` guard was called impossible
        self.assertEqual(logic.solve(t("x", "==", None)), (logic.SAT, {"x": None}))
        self.assertEqual(logic.solve(t("x", "in", [None, 1]))[0], logic.SAT)
        self.assertEqual(logic.solve({"all": [t("x", "==", None), t("x", "!=", None)]})[0], logic.UNSAT)
        self.assertEqual(logic.solve({"all": [t("x", "in", [None]), t("x", "!=", None)]})[0], logic.UNSAT)
        self.assertTrue(satisfiable([t("x", "==", None)]))
        self.assertEqual(logic.example_text({"x": None}), "x = null")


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
        odd = self.moves(t("when", "<", "noon"), t("when", ">", "9am"))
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
        m = self.moves(t("when", "<", "noon"), t("when", ">", "9am"))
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


def two_moves(ga, gb):
    return machine("m", [{"id": "a", "kind": "initial"}, "b", "c"], [
        {"id": "t1", "from": "a", "event": "go", "to": "b", "guard": "g1", "guard_expr": ga, "evidence": [{"file": "f.py", "line": 1}]},
        {"id": "t2", "from": "a", "event": "go", "to": "c", "guard": "g2", "guard_expr": gb, "evidence": [{"file": "f.py", "line": 2}]}])


def rel(var, op, var2, **more):
    return {"var": var, "op": op, "var2": var2, **more}


def whole(var, op, value):
    return {"var": var, "op": op, "value": value, "int": True}


class QuickContradictions(unittest.TestCase):
    def test_a_condition_with_its_own_negation_is_impossible_even_beside_a_huge_tree(self):
        huge = {"all": [{"any": [t("a", "==", i) for i in range(20)]} for _ in range(3)]}
        for expr in ({"all": [t("x", ">", 5), {"not": t("x", ">", 5)}]},
                     {"all": [t("x", ">", 5), t("x", "<=", 5)]},
                     {"all": [huge, call("f()"), {"not": call("f()")}]},
                     {"all": [huge, {"var": "u", "op": "<", "var2": "v"}, {"var": "u", "op": ">=", "var2": "v"}]},
                     {"any": []},
                     {"not": {"any": [t("x", ">", 5), {"not": t("x", ">", 5)}]}}):
            self.assertEqual(logic.solve(expr)[0], logic.UNSAT, expr)

    def test_the_quick_check_never_claims_more_than_it_proves(self):
        for expr in ({"any": [t("x", ">", 5), {"not": t("x", ">", 5)}]}, {"all": [t("x", ">", 5), t("x", "<", 9)]},
                     {"all": [call("f()"), call("g()")]}, {"not": {"all": [t("x", ">", 5), t("y", "<", 1)]}}):
            self.assertFalse(logic.quick_unsat(expr), expr)
            self.assertEqual(logic.solve(expr)[0], logic.SAT, expr)

    def test_a_branch_is_impossible_when_every_value_that_could_fit_is_ruled_out_even_if_a_term_is_undecidable(self):
        self.assertEqual(logic.solve({"all": [t("x", ">=", 5), t("x", "<=", 5), t("x", "!=", 5)]})[0], logic.UNSAT)
        self.assertEqual(logic.solve({"all": [t("x", "==", "a"), t("x", "!=", "a"), t("x", "<", "m")]})[0], logic.UNSAT)
        self.assertEqual(logic.solve({"all": [t("x", "==", "a"), t("x", "<", "m")]})[0], logic.UNKNOWN)  # a real unknown stays one


class WholeNumbers(unittest.TestCase):
    def test_a_count_cannot_sit_strictly_between_neighbours(self):
        self.assertEqual(logic.solve({"all": [whole("n", ">", 0), whole("n", "<", 1)]})[0], logic.UNSAT)
        self.assertEqual(logic.solve({"all": [t("n", ">", 0), t("n", "<", 1)]})[0], logic.SAT)  # a price could be 0.5
        self.assertEqual(logic.solve({"all": [whole("n", ">", 0), whole("n", "<", 3), whole("n", "!=", 1), whole("n", "!=", 2)]})[0], logic.UNSAT)
        self.assertEqual(logic.solve({"all": [whole("n", "==", 1.5)]})[0], logic.UNSAT)
        self.assertEqual(logic.solve({"all": [whole("n", "in", [0.5, 1.5])]})[0], logic.UNSAT)

    def test_examples_are_whole_numbers(self):
        for expr in ({"all": [whole("n", ">", 0.2), whole("n", "<", 5)]}, whole("n", ">", 2.5), whole("n", "<", -0.5),
                     {"all": [whole("n", ">=", 1), whole("n", "!=", 1)]}, whole("n", "!=", 0)):
            verdict, wit = logic.solve(expr)
            self.assertEqual(verdict, logic.SAT, expr)
            self.assertEqual(wit["n"], int(wit["n"]), expr)
        self.assertEqual(logic.solve({"all": [whole("n", ">", 0.2), whole("n", "<", 5)]})[1]["n"], 1)

    def test_the_int_mark_on_one_move_reaches_the_overlap_of_two_moves(self):
        # one move says n > 0, the other n < 1: only fractions are in both, and a count has none
        m = two_moves(whole("n", ">", 0), t("n", "<", 1))
        self.assertIsNone(guard_overlap_detail(*m["transitions"])[0])
        m = two_moves(t("n", ">", 0), t("n", "<", 1))
        self.assertEqual(guard_overlap_detail(*m["transitions"])[0], "definite")

    def test_int_must_be_true_or_false(self):
        self.assertTrue(logic.tree_errors({**t("n", ">", 0), "int": "yes"}))
        self.assertEqual(logic.tree_errors(whole("n", ">", 0)), [])


class TwoVariables(unittest.TestCase):
    def holds(self, terms, wit):
        env = {k: v for k, v in wit.items() if not k.startswith("\1")}
        return all(logic._holds(x["op"], env[x["var"]], env[x["var2"]] if "var2" in x else x["value"]) for x in terms)

    def test_shape(self):
        self.assertEqual(logic.tree_errors(rel("used", "<", "limit")), [])
        self.assertEqual(logic.tree_errors(rel("used", "<", "limit", int=True)), [])
        for bad in ({"var": "x", "op": "<", "var2": "y", "value": 1}, {"var": "x", "op": "<"}, rel("x", "in", "y"),
                    rel("x", "<", ""), {"var": "x", "op": "<", "var2": "y", "extra": 1}):
            self.assertTrue(logic.tree_errors(bad), bad)

    def test_a_pair_that_cannot_both_hold_is_impossible(self):
        for terms in ([rel("a", "<", "b"), rel("a", ">=", "b")], [rel("a", "<", "b"), rel("b", "<", "a")],
                      [rel("a", "<", "b"), rel("b", "<", "c"), rel("c", "<", "a")], [rel("a", "==", "b"), rel("a", "!=", "b")],
                      [rel("a", "==", "b"), rel("b", "==", "c"), rel("a", "!=", "c")], [rel("a", "<", "a")], [rel("a", "!=", "a")]):
            self.assertEqual(logic.solve({"all": terms})[0], logic.UNSAT, terms)
        for terms in ([rel("a", "<=", "a")], [rel("a", "==", "a")]):
            self.assertEqual(logic.solve({"all": terms})[0], logic.SAT, terms)

    def test_an_example_is_returned_only_when_it_is_checked(self):
        for terms in ([rel("a", "<", "b")], [rel("a", "<", "b"), t("b", "<", 5), t("a", ">", 3)],
                      [rel("a", "<", "b"), rel("b", "<", "c")], [rel("a", "!=", "b"), t("a", "==", "x")],
                      [rel("used", ">=", "limit"), t("limit", "==", 10)], [rel("a", "<", "b", int=True), t("a", ">", 0), t("b", "<", 3)]):
            verdict, wit = logic.solve({"all": terms})
            self.assertEqual(verdict, logic.SAT, terms)
            self.assertTrue(self.holds(terms, wit), (terms, wit))
        _, wit = logic.solve({"all": [rel("a", "<", "b", int=True), t("a", ">", 0), t("b", "<", 3)]})
        self.assertEqual((wit["a"], wit["b"]), (1, 2))

    def test_whole_numbers_leave_no_room_between_neighbours(self):
        # a < b with both whole, a >= 1 and b <= 1 has no answer; here it is only "could not decide", never "no"
        verdict, _ = logic.solve({"all": [rel("a", "<", "b", int=True), t("a", ">=", 1), t("b", "<=", 1)]})
        self.assertNotEqual(verdict, logic.SAT)

    def test_when_no_example_is_found_it_is_could_not_decide_never_no(self):
        verdict, _ = logic.solve({"all": [rel("a", "==", "b"), t("a", "==", 1), t("b", "==", 2)]})
        self.assertEqual(verdict, logic.UNKNOWN)
        m = two_moves(rel("a", "==", "b"), {"all": [t("a", "==", 1), t("b", "==", 2)]})
        self.assertEqual(guard_overlap_detail(*m["transitions"])[0], "undecided")

    def test_the_overlap_of_two_moves_with_two_variable_conditions(self):
        m = two_moves(rel("used", "<", "limit"), rel("used", ">=", "limit"))
        self.assertIsNone(guard_overlap_detail(*m["transitions"])[0])
        m = two_moves(rel("used", "<", "limit"), t("used", "<", 5))
        level, wit = guard_overlap_detail(*m["transitions"])
        self.assertEqual(level, "definite")
        self.assertIn("used", wit)

    def test_the_report_words_a_two_variable_comparison(self):
        node = plain.cond_node(rel("used_bytes", "<", "limit"))
        self.assertEqual(node["code"], "used_bytes < limit")
        self.assertIn("less than", node["text"])
        self.assertNotIn("None", node["text"])

    def test_a_literal_that_looks_like_a_name_warns(self):
        warn = logic.tree_warnings(t("user.id", "==", "order.owner_id"))
        self.assertEqual(len(warn), 1)
        self.assertIn("var2", warn[0])
        self.assertTrue(logic.tree_warnings({"all": [t("a", "==", "b"), t("b", ">", 1)]}))  # "b" is a variable in the same tree
        self.assertTrue(logic.tree_warnings(t("s", "in", ["paid", "Status.SHIPPED"])))
        self.assertEqual(logic.tree_warnings({"all": [t("order.region", "==", "EU"), t("status", "==", "paid")]}), [])
        self.assertEqual(logic.tree_warnings(rel("a", "<", "b")), [])

    def test_validate_warns_about_a_name_in_value_but_keeps_the_fragment(self):
        f = Shapes().frag(t("user.id", "==", "order.owner_id"))
        errors, warnings = check_fragment(f, Shapes.files)
        self.assertEqual(errors, [])
        self.assertTrue(any("var2" in w for w in warnings))
        self.assertEqual(check_fragment(Shapes().frag(rel("user.id", "==", "order.owner_id")), Shapes.files), ([], []))


class ReviewFindings(unittest.TestCase):
    def test_true_false_beside_numbers_is_never_a_proved_no(self):
        for expr in ({"all": [t("x", "==", 1), t("x", "!=", True)]}, {"all": [t("x", "==", 0), t("x", "!=", False)]},
                     {"all": [t("x", "==", True), t("x", "!=", 1)]}, {"all": [t("x", "in", [1]), t("x", "not in", [True])]},
                     {"all": [t("x", "in", [1, 2]), t("x", "!=", True), t("x", "!=", 2)]}):
            self.assertEqual(logic.solve(expr)[0], logic.UNKNOWN, expr)

    def test_a_whole_number_example_never_collides_with_false_or_true(self):
        self.assertEqual(logic.solve(whole("b", "!=", False))[0], logic.UNKNOWN)
        self.assertEqual(logic.solve(whole("b", "not in", [False, "a"]))[0], logic.UNKNOWN)

    def test_not_is_pushed_through_only_comparisons_that_have_an_exact_opposite(self):
        text = {"not": {"any": [t("x", "<", "a"), t("x", ">=", "a")]}}
        self.assertNotEqual(logic.solve(text)[0], logic.UNSAT)  # x = 5 makes both false
        self.assertEqual(logic.solve({"not": {"any": [t("x", "<", 3), t("x", ">=", 3)]}})[0], logic.UNSAT)
        self.assertNotEqual(logic.solve({"all": [{"var": "x", "op": "~", "value": 1}]})[0], logic.UNSAT)

    def test_very_large_whole_numbers_stay_exact(self):
        big = 2 ** 53
        self.assertEqual(logic.solve({"all": [whole("x", ">=", big + 1), whole("x", "<=", big + 1), whole("x", "!=", big)]})[1], {"x": big + 1})
        self.assertEqual(logic.solve({"all": [t("x", "==", big + 1), t("x", ">", big)]})[0], logic.SAT)
        verdict, wit = logic.solve({"all": [whole("x", ">=", big + 1), whole("x", "<", big + 2)]})
        self.assertEqual((verdict, wit["x"]), (logic.SAT, big + 1))
        self.assertNotEqual(logic.solve(t("x", ">", 10 ** 400))[0], logic.UNSAT)  # too big for a decimal: could not decide, no crash

    def test_a_wide_condition_with_a_long_chain_stays_quick(self):
        import time
        chain = [rel(f"v{i}", "<", f"v{i + 1}") for i in range(11)]
        wide = [{"any": [t(f"w{i}", "==", 1), t(f"w{i}", "==", 2)]} for i in range(8)]
        start = time.time()
        verdict, wit = logic.solve({"all": chain + wide})
        self.assertLess(time.time() - start, 2.0)
        self.assertEqual(verdict, logic.SAT)  # found by following the chain, not in name order
        self.assertTrue(all(wit[f"v{i}"] < wit[f"v{i + 1}"] for i in range(11)))


class RandomTrees(unittest.TestCase):
    """Every yes comes with an example that makes the condition true; every no holds on a grid of values."""
    GRID_INT = list(range(-2, 8))
    GRID_ANY = [x / 2 for x in range(-4, 16)]

    @staticmethod
    def holds(n, env):
        if isinstance(n, list):
            n = {"all": n}
        if "op" in n:
            a = env[n["var"]]
            b = env[n["var2"]] if "var2" in n else n["value"]
            return logic._holds(n["op"], a, b)
        if "call" in n:
            return env["\1" + n["call"]]
        if "not" in n:
            return not RandomTrees.holds(n["not"], env)
        return all(RandomTrees.holds(c, env) for c in n["all"]) if "all" in n else any(RandomTrees.holds(c, env) for c in n["any"])

    def make(self, rng, ints):
        def term():
            v = rng.choice("xyz")
            op = rng.choice(logic.OPS)
            kind = rng.random()
            mark = {"int": True} if v in ints else {}
            if kind < 0.3 and op not in ("in", "not in"):
                return {"var": v, "op": op, "var2": rng.choice([x for x in "xyz" if x != v] + [v] * (rng.random() < 0.1)), **mark}
            val = rng.choice([0, 1, 2, 3, 4.5, 0.5])
            return {"var": v, "op": op, "value": [val, val + 1] if op in ("in", "not in") else val, **mark}

        def rand(d=0):
            if d > 2 or rng.random() < 0.4:
                return term() if rng.random() < 0.9 else {"call": rng.choice(["f()", "g()"])}
            k = rng.choice(["all", "any", "not"])
            return {"not": rand(d + 1)} if k == "not" else {k: [rand(d + 1) for _ in range(rng.randint(1, 3))]}
        return rand()

    def test_random_conditions(self):
        import itertools
        import random
        rng = random.Random(2024)
        counts = {logic.SAT: 0, logic.UNSAT: 0, logic.UNKNOWN: 0}
        for _ in range(500):
            expr = self.make(rng, {v for v in "xyz" if rng.random() < 0.4})
            # a variable is a whole number when any term says so (for a two-variable term, both of its variables)
            ints = {n for leaf in logic.leaves(expr) if leaf.get("int") for n in (leaf["var"], leaf.get("var2")) if n}
            verdict, wit = logic.solve(expr)
            counts[verdict] += 1
            if verdict == logic.SAT:
                env = {"x": 0, "y": 1, "z": 2, "\1f()": False, "\1g()": False}
                if any(isinstance(v, dict) for v in wit.values()):
                    continue
                env.update(wit)
                for v in ints:
                    self.assertEqual(env[v], int(env[v]), (expr, wit))
                self.assertTrue(self.holds(expr, env), (expr, wit))
            elif verdict == logic.UNSAT:
                grids = [self.GRID_INT if v in ints else self.GRID_ANY for v in "xyz"]
                for x, y, z, f, g in itertools.product(*grids, (False, True), (False, True)):
                    self.assertFalse(self.holds(expr, {"x": x, "y": y, "z": z, "\1f()": f, "\1g()": g}), expr)
        self.assertGreater(counts[logic.SAT], 100)
        self.assertGreater(counts[logic.UNSAT], 5)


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
