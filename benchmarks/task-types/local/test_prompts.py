"""Checks for the native TS-Ettin prompt study. No inference or private files required."""

import unittest

from quick_type_prompts import score, spec, state


class PromptTest(unittest.TestCase):
    def setUp(self):
        self.training = {
            f"path{i}": [f"sample {i} {j}" for j in range(4)] for i in range(43)
        }
        self.training["unspecified"] = ["one", "two", "three", "four"]

    def test_single_changes(self):
        base = spec("baseline", self.training)
        for name, index in [
            ("instructions", 0),
            ("criteria", 2),
            ("examples", 0),
            ("structured", 1),
        ]:
            variant = spec(name, self.training)
            self.assertEqual([i for i in range(3) if base[i] != variant[i]], [index])
            self.assertEqual(len(variant[-1]), 44)
        self.assertEqual(state("context", "test")["activity"], "test")
        self.assertEqual(spec("examples", self.training)[0].count(" -> "), 4)

    def test_rich_unprompted_preserves_options(self):
        prompt, field, options = spec("rich_unprompted", self.training)
        self.assertIsNone(prompt)
        self.assertEqual(field, "name")
        self.assertEqual(options, spec("criteria", self.training)[-1])
        self.assertEqual(options[1], "path1 (sample 1 1, sample 1 2, sample 1 3)")

    def test_multi_answer_and_no_match(self):
        rows = [["a", [1, 2]], ["b", []], ["c", [2]], ["d", []]]
        predictions = [[0, 2, 3, 1], [1, 3, 1, 2], [2, 3, 1, 2], [3, 2, 1, 0]]
        self.assertEqual(
            score(predictions, rows, 3),
            {"total": 4, "correct": 2, "correct_none": 1, "false_none": 1, "top3": 3},
        )


if __name__ == "__main__":
    unittest.main()
