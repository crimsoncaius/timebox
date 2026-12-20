"""Prepare an isolated Timebox Review simulator build. Never contacts a host."""

import argparse
import json
import plistlib
import re
from pathlib import Path
from xml.parsers.expat import ExpatError

BUNDLE = "com.timebox.ios.review"
FIELDS = {
    "TIMEBOX_API_ORIGIN": "TimeboxAPIOrigin",
    "TIMEBOX_SUPABASE_PROJECT": "TimeboxSupabaseProject",
    "TIMEBOX_PUBLISHABLE_KEY": "TimeboxPublishableKey",
    "TIMEBOX_CALLBACK_HOST": "TimeboxCallbackHost",
}


def read_json(path):
    def distinct(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate JSON field.")
        return result

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=distinct)


def hosted_domain(host):
    return len(host) <= 253 and not host.endswith(".localhost") and re.fullmatch(
        r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host
    )


def check_settings(settings):
    # Mirror AccountDeployment(hosted:). Validate the original string so URL
    # normalization cannot silently remove credentials, path or whitespace.
    if not isinstance(settings, dict) or settings.keys() != FIELDS.keys():
        raise ValueError("Use exactly the four public settings from ios/Config/Staging.json.example.")
    if not all(isinstance(value, str) for value in settings.values()):
        raise ValueError("All settings must be strings.")
    match = re.fullmatch(r"https://([a-z0-9.-]+)(?::([1-9][0-9]{0,4}))?/?", settings["TIMEBOX_API_ORIGIN"])
    if not match or not hosted_domain(match[1]) or int(match[2] or 443) > 65535:
        raise ValueError("TIMEBOX_API_ORIGIN requires a bare HTTPS origin with a lowercase DNS hostname.")
    if not hosted_domain(settings["TIMEBOX_CALLBACK_HOST"]):
        raise ValueError("TIMEBOX_CALLBACK_HOST requires a lowercase DNS hostname alone.")
    if not re.fullmatch("[a-z0-9]{20}", settings["TIMEBOX_SUPABASE_PROJECT"]):
        raise ValueError("TIMEBOX_SUPABASE_PROJECT requires 20 lowercase letters or digits.")
    if not re.fullmatch("sb_publishable_[A-Za-z0-9_-]+", settings["TIMEBOX_PUBLISHABLE_KEY"]):
        raise ValueError("TIMEBOX_PUBLISHABLE_KEY requires a public sb_publishable_ key.")


def xcconfig(settings):
    # Two consecutive slashes begin an xcconfig comment. Expand the empty
    # setting only after parsing. Never apply these overrides to Dev or Beta.
    values = {**settings, "TIMEBOX_PHONE_PLAN_ENABLED": ""}
    return "".join(
        f"{name}[config=Review][sdk=iphonesimulator*] = {value.replace('//', '/$()/')}\n"
        for name, value in values.items()
    )


def association(prefix):
    if not re.fullmatch("[A-Z0-9]{10}", prefix):
        raise ValueError("The App ID prefix requires ten uppercase letters or digits.")
    detail = {"appIDs": [f"{prefix}.{BUNDLE}"], "components": [{"/": "/callback/*"}]}
    return {"applinks": {"details": [detail]}}


def bundle_info(bundle):
    try:
        info = plistlib.loads((bundle / "Info.plist").read_bytes())
        if not isinstance(info, dict):
            raise plistlib.InvalidFileException
    except (ValueError, ExpatError, plistlib.InvalidFileException):
        raise ValueError("Unreadable bundle Info.plist.") from None
    return info


def inspect_app(path, settings):
    """Compare the final expanded app and extension plists without printing keys."""
    info = bundle_info(path)
    control = bundle_info(path / "PlugIns/TimeboxControls.appex")
    if info.get("TimeboxEnvironment") != "Review" or info.get("CFBundleIdentifier") != BUNDLE:
        raise ValueError("Expected a Timebox Review app.")
    if control.get("CFBundleIdentifier") != BUNDLE + ".controls":
        raise ValueError("Expected the Review control extension.")
    for bundle in (info, control):
        if bundle.get("DTPlatformName") != "iphonesimulator":
            raise ValueError("Expected iPhone Simulator builds for both bundles.")
    for name, key in FIELDS.items():
        if info.get(key) != settings[name]:
            raise ValueError(f"The built app does not match {name}.")
    if info.get("TimeboxPhonePlanEnabled") != "":
        raise ValueError("Keep phone plans disabled for this check.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("settings", type=Path, help="public JSON settings, see ios/Config/Staging.json.example")
    parser.add_argument("--output", type=Path, help="new directory for Review.xcconfig")
    parser.add_argument("--app-prefix", help="generate the association file for this App ID prefix")
    parser.add_argument("--check-aasa", type=Path, help="compare a local copy with the dedicated callback policy")
    parser.add_argument("--check-app", type=Path, help="check a built Review simulator Timebox.app")
    args = parser.parse_args(argv)
    if args.check_aasa and not args.app_prefix:
        parser.error("--check-aasa requires --app-prefix")
    try:
        settings = read_json(args.settings)
        check_settings(settings)
        expected = association(args.app_prefix) if args.app_prefix is not None else None
        if args.check_aasa and read_json(args.check_aasa) != expected:
            raise ValueError("Expected only the Review application and /callback/* on the dedicated host.")
        if args.check_app:
            inspect_app(args.check_app, settings)
        if args.output:
            args.output.mkdir(mode=0o700, parents=True)
            with (args.output / "Review.xcconfig").open("x", encoding="utf-8") as file:
                file.write(xcconfig(settings))
            if expected:
                target = args.output / ".well-known"
                target.mkdir()
                with (target / "apple-app-site-association").open("x", encoding="utf-8") as file:
                    file.write(json.dumps(expected, indent=2) + "\n")
    except FileExistsError:
        parser.error("Choose a new output directory. Existing files were left in place.")
    except (OSError, UnicodeError):
        parser.error("Cannot read or write the requested files. Check paths, permissions and encoding.")
    except ValueError as error:
        parser.error(str(error))
    print("Local Review checks passed. No network, sign-in or device checks were performed.")


if __name__ == "__main__":
    main()
