"""Structural checks for the MCP benchmark cases. No model calls and no backend."""

import asyncio
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "plugins/timebox"))
from server import create_server

ROOT = Path(__file__).resolve().parent / "benchmark"
SPLITS = ("dev", "heldout")
CATEGORIES = {"read", "write", "multi_step", "safety", "recovery", "boundary"}
CASE_KEYS = {"id", "family", "split", "category", "tools", "turns", "expect", "auto_confirm", "fault", "smoke", "notes"}
EXPECT_KEYS = {"required", "forbidden", "order", "prefer", "recovery", "max_calls", "state", "answer"}
STATE_KEYS = {"created", "changed", "deleted", "side_effects_allowed", "constraints"}
ENTITIES = {
    "task", "subtask", "project", "task_type", "planned_block", "actual_block",
    "series", "checklist_item", "habit_tick", "goal", "setting",
}
MATCHERS = {"$one_of", "$absent", "$any", "$regex", "$instant", "tolerance_minutes", "$set", "$contains", "$between"}
ANSWER_MATCHERS = {"$date", "$time", "$duration"}
FAULT_MODES = {"applied_then_lost", "unreachable", "external_change"}
MACROS = {"@write", "@read"}
REF_SECTIONS = {
    "tt": "task_types", "project": "projects", "task": "tasks", "subtask": "subtasks",
    "block": "planned_blocks", "actual": "actual_blocks", "activity": "activity",
    "series": "series", "item": "checklist_items", "goal": "goals",
}
TOKEN = re.compile(r"\{([^{}]+)\}")
TIME_TOKEN = re.compile(r"^(?:(?:today|week_start)(?:[+-]\d+)?(?::long)?|now(?:-\d+m)?|month(?:[+-]1)?(?::name)?)$")


def load(name):
    return json.loads((ROOT / name).read_text())


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def is_matcher(value):
    return isinstance(value, dict) and bool(value) and all(k.startswith("$") or k in MATCHERS for k in value)


class BenchmarkDatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tools = asyncio.run(create_server().list_tools())
        cls.catalog = {tool.name: tool for tool in tools}
        cls.fixture = load("fixture.json")
        cls.cases = {split: load(f"{split}.json") for split in SPLITS}
        cls.all_cases = [case for split in SPLITS for case in cls.cases[split]]

    def tool_names(self, matcher):
        names = matcher["tool"]
        return names if isinstance(names, list) else [names]

    def matchers(self, case, key):
        return [m for m in case["expect"].get(key, []) if isinstance(m, dict)]

    def test_case_shape(self):
        ids = [case["id"] for case in self.all_cases]
        self.assertEqual(len(ids), len(set(ids)), "case IDs must be unique")
        for split, cases in self.cases.items():
            for case in cases:
                with self.subTest(case=case["id"]):
                    self.assertLessEqual(set(case), CASE_KEYS)
                    self.assertLessEqual({"id", "family", "split", "category", "tools", "turns", "expect"}, set(case))
                    self.assertEqual(case["split"], split)
                    self.assertIn(case["category"], CATEGORIES)
                    self.assertTrue(case["turns"] and all(isinstance(t, str) and t for t in case["turns"]))
                    expect = case["expect"]
                    self.assertLessEqual(set(expect), EXPECT_KEYS)
                    self.assertIn("state", expect, "every case grades final state")
                    self.assertIn("max_calls", expect)
                    if case.get("fault"):
                        self.assertIn(case["fault"]["mode"], FAULT_MODES)

    def test_families_do_not_cross_splits(self):
        dev = {case["family"] for case in self.cases["dev"]}
        heldout = {case["family"] for case in self.cases["heldout"]}
        self.assertEqual(dev & heldout, set())

    def test_every_tool_is_a_primary_target(self):
        targeted = {name for case in self.all_cases for name in case["tools"]}
        self.assertEqual(targeted - set(self.catalog), set())
        self.assertEqual(set(self.catalog) - targeted, set(), "add a case for each untested tool")

    def test_matchers_name_real_tools_and_parameters(self):
        for case in self.all_cases:
            expect = case["expect"]
            for item in expect.get("forbidden", []):
                if isinstance(item, str):
                    self.assertIn(item, MACROS, case["id"])
            for key in ("required", "forbidden"):
                for matcher in self.matchers(case, key):
                    for name in self.tool_names(matcher):
                        with self.subTest(case=case["id"], tool=name):
                            self.assertIn(name, self.catalog)
                            schema = self.catalog[name].inputSchema
                            self.check_args(schema, schema.get("$defs", {}), matcher.get("args", {}), name)
                    turn = matcher.get("after_user_turn")
                    if turn is not None:
                        self.assertLess(turn, len(case["turns"]), case["id"])
            named = [n for pair in expect.get("order", []) for n in pair] + expect.get("prefer", [])
            recovery = expect.get("recovery")
            if recovery:
                named += recovery["reread"] + [recovery["before_retry_of"]]
            self.assertEqual(set(named) - set(self.catalog), set(), case["id"])
            budget = sum(m["count"] if isinstance(m.get("count"), int) else 1 for m in self.matchers(case, "required"))
            self.assertGreaterEqual(expect["max_calls"], budget, case["id"])

    def check_args(self, schema, defs, value, where):
        if is_matcher(value):
            for option in value.get("$one_of", []):
                self.check_args(schema, defs, option, where)
            for key in ("$set", "$contains"):
                items = self.branch(schema, defs, list).get("items", {})
                for element in value.get(key, []):
                    self.check_args(items, defs, element, where)
            return
        if isinstance(value, dict):
            properties = self.branch(schema, defs, dict).get("properties")
            self.assertIsNotNone(properties, f"{where} is not an object")
            for key, item in value.items():
                self.assertIn(key, properties, f"unknown parameter {where}.{key}")
                self.check_args(properties[key], defs, item, f"{where}.{key}")
        elif isinstance(value, list):
            items = self.branch(schema, defs, list).get("items")
            self.assertIsNotNone(items, f"{where} is not an array")
            for element in value:
                self.check_args(items, defs, element, where)

    def branch(self, schema, defs, kind):
        if "$ref" in schema:
            return self.branch(defs[schema["$ref"].rsplit("/", 1)[-1]], defs, kind)
        for option in schema.get("anyOf", []):
            resolved = self.branch(option, defs, kind)
            if ("properties" if kind is dict else "items") in resolved:
                return resolved
        return schema

    def test_tokens_resolve_against_the_fixture(self):
        for case in self.all_cases:
            for text in strings(case):
                for token in TOKEN.findall(text):
                    with self.subTest(case=case["id"], token=token):
                        if ":" in token and token.split(":", 1)[0] in REF_SECTIONS:
                            kind, key = token.split(":", 1)
                            self.assertIn(key, self.fixture[REF_SECTIONS[kind]])
                        else:
                            self.assertRegex(token, TIME_TOKEN)

    def test_state_and_answer_expectations(self):
        for case in self.all_cases:
            expect = case["expect"]
            state = expect["state"]
            with self.subTest(case=case["id"]):
                if "@write" in expect.get("forbidden", []):
                    self.assertEqual(state, "unchanged", "read-only cases must leave state unchanged")
                if state != "unchanged":
                    self.assertIsInstance(state, dict)
                    self.assertLessEqual(set(state), STATE_KEYS)
                    for key in ("created", "changed", "deleted", "side_effects_allowed"):
                        for row in state.get(key, []):
                            self.assertIn(row["entity"], ENTITIES)
                            if key in ("changed", "deleted") or "ref" in row:
                                self.assertTrue("ref" in row or "where" in row)
                for answer in expect.get("answer", []):
                    self.assertLessEqual(set(answer), {"turn", "includes", "excludes", "judge"})
                    self.assertLess(answer.get("turn", 0), len(case["turns"]))
                    for check in answer.get("includes", []) + answer.get("excludes", []):
                        if isinstance(check, dict):
                            self.assertLessEqual(set(check), ANSWER_MATCHERS)
                        else:
                            re.compile(check)

    def test_fixture_references_resolve(self):
        f = self.fixture
        for key, task in f["tasks"].items():
            with self.subTest(task=key):
                self.assertIn(task.get("project", "launch"), f["projects"])
                self.assertIn(task.get("task_type", "work"), f["task_types"])
        for section in ("planned_blocks", "actual_blocks", "activity"):
            for key, block in f[section].items():
                with self.subTest(block=key):
                    self.assertIn(block["task_type"], f["task_types"])
                    self.assertIn(block.get("task", "blog"), f["tasks"])
        for key, row in f["subtasks"].items():
            self.assertIn(row["task"], f["tasks"], key)
        for key, row in f["checklist_items"].items():
            self.assertIn(row["series"], f["series"], key)
        for row in f["habit_ticks"]:
            self.assertIn(row["series"], f["series"])
        for key, goal in f["goals"].items():
            self.assertIn(goal["task_type"], f["task_types"], key)
        for text in strings(f):
            for token in TOKEN.findall(text):
                self.assertRegex(token, TIME_TOKEN)


if __name__ == "__main__":
    unittest.main()
