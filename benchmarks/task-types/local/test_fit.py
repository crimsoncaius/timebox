"""Run with PYTHONPATH=backend/scripts and the offline model environment."""

import unittest

import numpy as np
from quick_type_fit import classify, train, verify_split


class FitTest(unittest.TestCase):
    def test_permuting_categories_preserves_prediction(self):
        x = np.eye(3)
        labels = np.arange(3)
        first, strong = classify(x, train(x, labels, 3), labels)
        self.assertEqual(first[:, 0].tolist(), [0, 1, 2])
        self.assertEqual(strong.tolist(), [True, True, False])
        permutation = np.array([1, 0, 2])
        changed, strong2 = classify(x, train(x, permutation, 3), permutation)
        np.testing.assert_array_equal(first[:, 0], permutation[changed[:, 0]])
        np.testing.assert_array_equal(strong, strong2)

    def test_tie_is_not_strong(self):
        x = np.eye(3)
        labels = np.arange(3)
        _, strong = classify(np.array([[0.5, 0.5, 0]]), train(x, labels, 3), labels)
        self.assertFalse(strong[0])

    def test_reject_reused_examples(self):
        with self.assertRaises(ValueError):
            verify_split([["Going home!", [0]]], {"commute": ["going HOME"]})
        with self.assertRaises(ValueError):
            verify_split([["Hello", []], ["hello!", []]], {"a": ["okay"]})


if __name__ == "__main__":
    unittest.main()
