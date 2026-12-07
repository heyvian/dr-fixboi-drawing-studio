"""Upgrade an installed test build using a local Qt Installer Framework repository."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from install_test import installed_app
from updater import available_version

DESKTOP = Path(__file__).resolve().parent


def run(root, repository, project):
    command = "DrawingStudioMaintenance"
    updater = (
        root / f"{command}.app" / "Contents" / "MacOS" / command
        if sys.platform == "darwin" else root / f"{command}.exe"
    )
    expected = json.loads((DESKTOP.parent / "package.json").read_text(encoding="utf-8"))["version"]
    channel = [str(updater), "--set-temp-repository", repository.resolve().as_uri()]
    result = subprocess.run([*channel, "check-updates"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, check=True, timeout=120)
    if available_version(result.stdout) != expected:
        raise RuntimeError("The maintenance tool did not find the expected version.\n" + result.stdout)
    subprocess.run([
        *channel, "--accept-licenses", "--accept-obligations", "--confirm-command", "update",
    ], check=True, timeout=600)
    subprocess.run([
        sys.executable, str(DESKTOP / "test_run.py"), "--app", str(installed_app(root)), "--project-in", str(project),
    ], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--repository", type=Path, default=DESKTOP / "dist" / "updates")
    parser.add_argument("--project", type=Path, required=True)
    args = parser.parse_args()
    run(args.root.resolve(), args.repository, args.project)
