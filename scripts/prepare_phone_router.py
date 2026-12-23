"""Stage the verified Q1 graph for native builds. No runtime downloads."""

import argparse
import hashlib
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "backend/quick_owner"
BUILD = ROOT / "artifacts/phone-router"
ASSETS = BUILD / "assets/QuickOwner"
FILES = {
    "owner.onnx": "38c2d4015ce58fb0f8f9f4b5bfeca468658485d47123dfd3c5136284a5a9a2d9",
    "tokenizer.json": "858fe1cd418807d6c71c01e24b6d3239a224a1e3c995472fef20841e09eab056",
}
ORT = "https://api.nuget.org/v3-flatcontainer/microsoft.ml.onnxruntime/1.23.2/microsoft.ml.onnxruntime.1.23.2.nupkg"
ORT_HASH = "25fe172f7fcdf34f2b5b02c8b997f6b88abc282956849d4af4335af23d0c4e4a"


def matches(path, expected):
    if not path.is_file():
        return False
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            digest.update(chunk)
    return digest.hexdigest() == expected


def stage(source, destination):
    if not destination.exists() or source.stat().st_mtime_ns != destination.stat().st_mtime_ns:
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            copy = Path(tmp) / destination.name
            shutil.copy2(source, copy)
            copy.replace(destination)


def prepare_ios():
    # Microsoft's package includes the static iOS device and Simulator XCFramework.
    package = BUILD / "onnxruntime-1.23.2.nupkg"
    if not matches(package, ORT_HASH):
        with urllib.request.urlopen(ORT, timeout=180) as response, package.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        if not matches(package, ORT_HASH):
            raise ValueError("Unexpected ONNX Runtime package")
    with zipfile.ZipFile(package) as archive:
        for name in ("LICENSE", "ThirdPartyNotices.txt"):
            (BUILD / ("ONNX-" + name)).write_bytes(archive.read(name))
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
            ios = archive.extract("runtimes/ios/native/onnxruntime.xcframework.zip", tmp)
            with zipfile.ZipFile(ios) as framework:
                framework.extractall(BUILD)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ios", action="store_true")
    args = parser.parse_args()
    ASSETS.mkdir(parents=True, exist_ok=True)
    if not matches(MODEL / "head.onnx", "899247dc8b91f84d2baeaa0db9ab20ea499013ae80bdf039a4a59345f9080314"):
        raise ValueError("Revalidate the Q1 graph after changing the classifier")
    if not all(matches(MODEL / name, expected) for name, expected in FILES.items()):
        subprocess.run(
            ["uv", "run", "--no-project", "--python", "3.12", "--with", "onnx==1.24.0",
             "python", "scripts/build_quick_owner.py"], cwd=ROOT / "backend", check=True,
        )
    for name, expected in FILES.items():
        stage(MODEL / name, ASSETS / name)
        if not matches(ASSETS / name, expected):
            raise ValueError("Unexpected mobile Q1 asset: " + name)
    stage(MODEL / "LICENSE", ASSETS / "LICENSE.txt")
    if args.ios:
        prepare_ios()


if __name__ == "__main__":
    main()
