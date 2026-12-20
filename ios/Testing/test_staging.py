"""Offline tests for preparing the Review simulator build."""

import contextlib
import io
import json
import plistlib
import tempfile
import unittest
from pathlib import Path

import staging

EXAMPLE = Path(__file__).resolve().parents[1] / "Config/Staging.json.example"
PREFIX = "A1B2C3D4E5"


class StagingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.settings = json.loads(EXAMPLE.read_text())

    def run_cli(self, *args, succeeds=True):
        log = io.StringIO()
        with contextlib.redirect_stderr(log), contextlib.redirect_stdout(log):
            if succeeds:
                staging.main(list(map(str, args)))
            else:
                with self.assertRaises(SystemExit) as error:
                    staging.main(list(map(str, args)))
                self.assertEqual(error.exception.code, 2)
        self.assertNotIn(self.settings["TIMEBOX_PUBLISHABLE_KEY"], log.getvalue())
        return log.getvalue()

    def test_unsigned_configuration_is_simulator_review_only(self):
        output = self.root / "Review"
        self.run_cli(EXAMPLE, "--output", output)
        config = output / "Review.xcconfig"
        self.assertEqual(list(output.iterdir()), [config])
        lines = config.read_text().splitlines()
        actual = {}
        for line in lines:
            key, value = line.split(" = ", 1)
            self.assertTrue(key.endswith("[config=Review][sdk=iphonesimulator*]"))
            self.assertNotIn("//", value)
            actual[key.split("[")[0]] = value.replace("$()", "")
        self.assertEqual(actual, {**self.settings, "TIMEBOX_PHONE_PLAN_ENABLED": ""})
        config.write_text("keep me")
        self.run_cli(EXAMPLE, "--output", output, succeeds=False)
        self.assertEqual(config.read_text(), "keep me")

    def test_matches_account_deployment_public_values(self):
        for origin in ["https://a.b.test", "https://api.example.test:1", "https://api.example.test:65535/"]:
            staging.check_settings({**self.settings, "TIMEBOX_API_ORIGIN": origin})
        invalid = {
            "TIMEBOX_API_ORIGIN": [
                "http://api.example.test", "https://127.0.0.1", "https://[::1]", "https://localhost",
                "https://a.localhost", "https://api", "https://API.example.test", "https://api.test:0",
                "https://api.test:00443", "https://api.test:65536", "https://user@api.test",
                "https://api.test/path", "https://api.test//", "https://api.test?", "https://api.test/#",
                "https://api.test\n", "https://api.test/$(ENV)",
            ],
            "TIMEBOX_CALLBACK_HOST": [
                "https://a.test", "a.test:443", "a.test/callback", "x.localhost", ".test", "a..test",
                "-a.test", "a-.test", "x." + "a" * 64, ("x." * 126) + "test", "a.test\nOTHER=yes",
            ],
            "TIMEBOX_SUPABASE_PROJECT": ["a" * 19, "A" * 20, "1234567890123456789_", None],
            "TIMEBOX_PUBLISHABLE_KEY": ["sb_secret_reject", "sb_publishable_", "sb_publishable_$(ENV)", 23],
        }
        for name, values in invalid.items():
            for value in values:
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    staging.check_settings({**self.settings, name: value})

    def test_invalid_json_or_private_settings_leave_no_files_or_credentials_in_logs(self):
        source = self.root / "input.json"
        output = self.root / "Review"
        for content in [
            "{}", "[]", "{", '{"TIMEBOX_API_ORIGIN":"https://other.example.test",' + EXAMPLE.read_text()[1:],
            json.dumps({**self.settings, "TIMEBOX_PUBLISHABLE_KEY": "sb_secret_never_print"}),
            json.dumps({**self.settings, "GOOGLE_CLIENT_SECRET": "never_print"}),
            json.dumps({**self.settings, "TIMEBOX_PHONE_PLAN_ENABLED": "YES"}),
        ]:
            source.write_text(content)
            log = self.run_cli(source, "--output", output, succeeds=False)
            self.assertNotIn("never_print", log)
            self.assertFalse(output.exists())

    def test_callback_policy_rejects_wrong_prefix_beta_or_broader_paths(self):
        dest = self.root / "Review"
        aasa = dest / ".well-known/apple-app-site-association"
        self.run_cli(EXAMPLE, "--output", dest, "--app-prefix", PREFIX)
        original = aasa.read_text()
        self.run_cli(EXAMPLE, "--check-aasa", aasa, "--app-prefix", PREFIX)
        self.run_cli(EXAMPLE, "--check-aasa", aasa, succeeds=False)
        for wrong in ["", "123", "1B2C3D4E5F"]:
            self.run_cli(EXAMPLE, "--check-aasa", aasa, "--app-prefix", wrong, succeeds=False)
        for text in [original.replace(".review", ""), original.replace("/callback/*", "/*"), "{}"]:
            aasa.write_text(text)
            self.run_cli(EXAMPLE, "--check-aasa", aasa, "--app-prefix", PREFIX, succeeds=False)

    def test_built_bundle_requires_exact_public_settings_and_control(self):
        app = self.root / "Timebox.app"
        control = app / "PlugIns/TimeboxControls.appex"
        control.mkdir(parents=True)
        info = {
            "CFBundleIdentifier": "com.timebox.ios.review", "DTPlatformName": "iphonesimulator",
            "TimeboxEnvironment": "Review", "TimeboxPhonePlanEnabled": "",
            **{key: self.settings[name] for name, key in staging.FIELDS.items()},
        }
        extension = {"CFBundleIdentifier": "com.timebox.ios.review.controls", "DTPlatformName": "iphonesimulator"}
        (control / "Info.plist").write_bytes(plistlib.dumps(extension))
        (app / "Info.plist").write_bytes(plistlib.dumps(info))
        self.run_cli(EXAMPLE, "--check-app", app)
        for change in [
            {"CFBundleIdentifier": "com.timebox.ios.dev"}, {"DTPlatformName": "iphoneos"},
            {"TimeboxEnvironment": "Beta"}, {"TimeboxAPIOrigin": "https:"}, {"TimeboxPhonePlanEnabled": "YES"},
            {"TimeboxPublishableKey": "sb_publishable_other"},
        ]:
            (app / "Info.plist").write_bytes(plistlib.dumps({**info, **change}))
            self.run_cli(EXAMPLE, "--check-app", app, succeeds=False)
        (app / "Info.plist").write_bytes(plistlib.dumps(info))
        extension["CFBundleIdentifier"] = "com.timebox.ios.controls"
        (control / "Info.plist").write_bytes(plistlib.dumps(extension))
        self.run_cli(EXAMPLE, "--check-app", app, succeeds=False)

    def test_malformed_plist_fails_without_revealing_content(self):
        for content in [b"<plist><integer>never_print</integer></plist>", plistlib.dumps([])]:
            (self.root / "Info.plist").write_bytes(content)
            log = self.run_cli(EXAMPLE, "--check-app", self.root, succeeds=False)
            self.assertNotIn("never_print", log)
