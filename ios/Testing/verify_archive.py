"""Build and inspect a local, unsigned iPhone archive. No signing or upload."""

import hashlib
import json
import os
import plistlib
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESULTS = Path(os.getenv("RESULT_DIR", ROOT / "artifacts/ios")).resolve()
ARCHIVE = RESULTS / "UnsignedLocal.xcarchive"
# Reserved DNS names and a synthetic public key exercise expansion without a
# real account. Keep every value local, even on a configured build machine.
SETTINGS = {
    "API_ORIGIN": ("TimeboxAPIOrigin", "https://api.timebox.invalid"),
    "SUPABASE_PROJECT": ("TimeboxSupabaseProject", "abcdefghijklmnopqrst"),
    "PUBLISHABLE_KEY": ("TimeboxPublishableKey", "sb_publishable_localfixture"),
    "CALLBACK_HOST": ("TimeboxCallbackHost", "login.timebox.invalid"),
    "PHONE_PLAN_ENABLED": ("TimeboxPhonePlanEnabled", ""),
}


def require(condition, detail):
    if not condition:
        raise SystemExit(f"Archive check failed: {detail}")


def inspect_archive(archive):
    app = archive / "Products/Applications/Timebox.app"
    control = app / "PlugIns/TimeboxControls.appex"
    activity = app / "Extensions/ActivityReport.appex"
    info = plistlib.loads((app / "Info.plist").read_bytes())
    extension = plistlib.loads((control / "Info.plist").read_bytes())
    report = plistlib.loads((activity / "Info.plist").read_bytes())
    require(report["CFBundleIdentifier"] == "com.timebox.ios.activity", "App Activity identifier")
    require(report["TimeboxActivityGroup"] == info["TimeboxActivityGroup"] == "group.com.timebox.ios.activity",
            "matching Beta App Activity group")
    for name in ("Timebox", "ActivityReport"):
        entitlements = plistlib.loads((ROOT / f"ios/Config/{name}.entitlements").read_bytes())
        require(entitlements["com.apple.security.application-groups"] == ["$(TIMEBOX_ACTIVITY_GROUP)"],
                f"App Activity group entitlement for {name}")
    require(report["CFBundleVersion"] == info["CFBundleVersion"], "App Activity build number")
    require(report["EXAppExtensionAttributes"]["EXExtensionPointIdentifier"]
            == "com.apple.deviceactivityui.report-extension", "App Activity report")
    subprocess.run(["xcrun", "lipo", "-verify_arch", "arm64", str(activity / report["CFBundleExecutable"])], check=True)
    for bundle, metadata, identifier in ((app, info, "com.timebox.ios"), (control, extension, "com.timebox.ios.controls")):
        require(metadata["CFBundleIdentifier"] == identifier, identifier)
        require(metadata["MinimumOSVersion"] == "18.0" and metadata["UIDeviceFamily"] == [1], "iPhone deployment")
        require(metadata["CFBundleVersion"] == info["CFBundleVersion"], "matching build numbers")
        actions = json.loads((bundle / "Metadata.appintents/extract.actionsdata").read_bytes())["actions"]
        intent = actions.get("QuickTrackingIntent", {})
        # Xcode emits 2 for requiresLocalDeviceAuthentication in both bundles.
        # The more permissive requiresAuthentication previously emitted 1.
        require(intent.get("authenticationPolicy") == 2 and intent.get("isAuthPolExplicit") is True
                and intent.get("openAppWhenRun") is True,
                f"Quick Tracking activation metadata in {identifier}")
        require(intent.get("parameters") == [], f"no planner data in Quick Tracking parameters in {identifier}")
        binary = bundle / metadata["CFBundleExecutable"]
        subprocess.run(["xcrun", "lipo", "-verify_arch", "arm64", str(binary)], check=True)
        content = binary.read_bytes()
        for marker in (b"TIMEBOX_DEV_PORT", b"TIMEBOX_TEST_RUN", b"signin.alice", b"Open sample day",
                       b"127.0.0.1:18056", b"Draft weekly plan", b"-account-ui-tests", b"-quick-tracking-denied"):
            require(marker not in content, f"Dev marker {marker!r} in {identifier}")
    require(extension["NSExtension"]["NSExtensionPointIdentifier"] == "com.apple.widgetkit-extension", "Quick Tracking")
    require(info["TimeboxEnvironment"] == "Beta", "build environment")
    for key, expected in SETTINGS.values():
        require(info[key] == expected, key)
    for key in ("NSMicrophoneUsageDescription", "NSSpeechRecognitionUsageDescription"):
        require(info[key].strip(), key)
    for resource in [*info["UIAppFonts"], "inter_ofl.txt", "manrope_ofl.txt"]:
        require((app / resource).stat().st_size > 0, resource)
    for name, digest in (
        ("owner.onnx", "38c2d4015ce58fb0f8f9f4b5bfeca468658485d47123dfd3c5136284a5a9a2d9"),
        ("tokenizer.json", "858fe1cd418807d6c71c01e24b6d3239a224a1e3c995472fef20841e09eab056"),
    ):
        require(hashlib.sha256((app / "QuickOwner" / name).read_bytes()).hexdigest() == digest, name)
    privacy = plistlib.loads((app / "PrivacyInfo.xcprivacy").read_bytes())
    require(any(item["NSPrivacyAccessedAPIType"] == "NSPrivacyAccessedAPICategoryUserDefaults" and
                "CA92.1" in item["NSPrivacyAccessedAPITypeReasons"] for item in privacy["NSPrivacyAccessedAPITypes"]),
            "app-local preferences declaration")
    print("Unsigned Beta, App Activity and Quick Tracking control passed the local packaging checks.")


if __name__ == "__main__":
    subprocess.run([
        "xcodebuild", "-project", "ios/Timebox.xcodeproj", "-scheme", "TimeboxBeta",
        "-destination", "generic/platform=iOS", "-derivedDataPath", str(RESULTS / "PhoneBuild"),
        "-archivePath", str(ARCHIVE), "-quiet", "CODE_SIGNING_ALLOWED=NO",
        *(f"TIMEBOX_{key}={value}" for key, (_, value) in SETTINGS.items()), "archive",
    ], check=True, cwd=ROOT)
    inspect_archive(ARCHIVE)
