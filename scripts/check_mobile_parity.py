"""Flag changes to only one native app. Reviewers still check behavior and evidence."""

import argparse
import os
import re
import subprocess
import sys

ANDROID = tuple(f"android/app/src/{source}/" for source in (
    "main", "accountReview", "debug", "dev", "google", "localRouter", "noRouter",
))
IOS = ("ios/Timebox/", "ios/TimeboxControls/", "ios/ActivityReport/", "ios/TimeboxCore/Sources/")
EXCEPTION = re.compile(
    r"^Mobile-parity: (user-only|already-aligned|platform-specific|blocked) - (\S[^\r\n]*)$",
    re.MULTILINE,
)


def check(paths, explanation):
    android = any(path.startswith(ANDROID) for path in paths)
    ios = any(path.startswith(IOS) for path in paths)
    if android == ios:
        return None
    for match in EXCEPTION.finditer(explanation):
        if len(match[2].split()) >= 4:
            return None
    missing = "iOS" if android else "Android"
    return (f"Missing {missing} app changes. Implement both sides or document a specific "
            "Mobile-parity exception as described in AGENTS.md. Tests alone do not count.")


def git(*args):
    return subprocess.check_output(["git", *args], text=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", help="Base commit or merge base")
    parser.add_argument("head", nargs="?", help="Omit to check the working tree")
    args = parser.parse_args()
    paths = git("diff", "--no-renames", "--name-only", "-z", args.base, *([args.head] if args.head else [])).split("\0")
    if not args.head:
        paths += git("ls-files", "--others", "--exclude-standard", "-z").split("\0")
    notes = git("log", "--format=%B", f"{args.base}..{args.head or 'HEAD'}")
    error = check(paths, notes + "\n" + os.getenv("MOBILE_PARITY_NOTE", ""))
    if error:
        sys.exit(error)
