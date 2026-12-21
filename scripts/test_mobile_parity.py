import unittest

from check_mobile_parity import check


class MobileParityTests(unittest.TestCase):
    android = "android/app/src/main/java/Day.kt"
    ios = "ios/Timebox/Day/Day.swift"

    def test_paired_and_non_app_changes(self):
        self.assertIsNone(check([self.android, self.ios], ""))
        self.assertIsNone(check(["ios/README.md", "android/app/src/test/java/DayTest.kt"], ""))

    def test_one_sided_changes(self):
        self.assertIn("iOS", check([self.android, "ios/TimeboxTests/Day.swift"], "Android screenshot"))
        self.assertIn("Android", check(["ios/TimeboxCore/Sources/Day.swift"], "Mobile-parity: skip"))
        self.assertIn("Android", check([self.ios], "Mobile-parity: blocked - TBD"))

    def test_documented_exception(self):
        note = "Mobile-parity: already-aligned - Android DayAnswer.kt already handles both lanes."
        self.assertIsNone(check([self.ios], note))


if __name__ == "__main__":
    unittest.main()
