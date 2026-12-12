"""Build the isolated Android client for scripts.review_accounts."""

import hashlib
import os
import subprocess
from pathlib import Path

from scripts.review_accounts import API_PORT, PROJECT, cli


def main():
    android = Path(__file__).resolve().parents[2] / "android"
    key = next(entry["api_key"] for entry in cli("projects", "api-keys") if entry["type"] == "publishable")
    subprocess.run(
        [
            "./gradlew",
            "testDebugUnitTest",
            "assembleDebug",
            "-PreviewApplicationIdSuffix=.issue353",
            f"-PreviewApiBaseUrl=http://10.0.2.2:{API_PORT}/",
            f"-PreviewSupabaseProject={PROJECT}",
        ],
        cwd=android,
        env={**os.environ, "ORG_GRADLE_PROJECT_reviewSupabasePublishableKey": key},
        check=True,
    )
    apk = android / "app/build/outputs/apk/debug/app-debug.apk"
    with apk.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    print(f"{apk} ({apk.stat().st_size} bytes) SHA-256 {digest}")


if __name__ == "__main__":
    main()
