"""Upgrade an installed test build using a local Qt Installer Framework repository."""
import argparse
import hashlib
import json
import os
import platform
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

from install_test import install_package, installed_app
from updater import available_version

DESKTOP = Path(__file__).resolve().parent


def verify_updater_waits_for_exit():
    with tempfile.TemporaryDirectory(prefix="Drawing Studio update ") as directory:
        folder = Path(directory)
        marker = folder / "launcher result.txt"
        if sys.platform == "win32":
            tool = folder / "Test Maintenance.cmd"
            tool.write_text(
                '@powershell.exe -NoProfile -NonInteractive -Command '
                '"$app = Get-Process -Id $env:STUDIO_LAUNCH_TEST_PID -ErrorAction SilentlyContinue; '
                "if ($app) { Set-Content -LiteralPath $env:STUDIO_LAUNCH_TEST_RESULT 'early' } "
                "else { Set-Content -LiteralPath $env:STUDIO_LAUNCH_TEST_RESULT '%1' }\"\n",
                encoding="utf-8",
            )
        else:
            tool = folder / "Test Maintenance"
            tool.write_text(
                '#!/bin/sh\nif kill -0 "$STUDIO_LAUNCH_TEST_PID" 2>/dev/null; then set -- early; fi\n'
                'printf "%s\\n" "$1" > "$STUDIO_LAUNCH_TEST_RESULT"\n',
                encoding="utf-8",
            )
            tool.chmod(0o700)
        subprocess.run([sys.executable, "-c", "\n".join([
            "import os, sys, time",
            "from pathlib import Path",
            "from PySide6.QtCore import QCoreApplication",
            "from updater import start_updater_after_exit",
            "app = QCoreApplication([])",
            "os.environ['STUDIO_LAUNCH_TEST_PID'] = str(os.getpid())",
            "if not start_updater_after_exit(Path(sys.argv[1])): sys.exit(1)",
            "time.sleep(1)",
        ]), str(tool)], cwd=DESKTOP, env={**os.environ, "STUDIO_LAUNCH_TEST_RESULT": str(marker)},
            check=True, timeout=15)
        deadline = time.monotonic() + 15
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        if not marker.exists() or marker.read_text(encoding="utf-8").strip() != "--updater":
            raise RuntimeError("The maintenance tool did not start with --updater after Drawing Studio exited.")


def published_installer(site, expected, work):
    base = site.rstrip("/") + "/"
    with urlopen(base + "downloads/manifest.json", timeout=40) as response:
        releases = json.load(response)
    release = next((item for item in releases if re.fullmatch(r"desktop-v\d+\.\d+\.\d+", item["tag_name"])), None)
    if release is None:
        raise RuntimeError("The website did not list an official desktop release to upgrade.")
    previous = release["tag_name"].removeprefix("desktop-v")
    if tuple(map(int, previous.split("."))) >= tuple(map(int, expected.split("."))):
        print(f"The website already serves V{previous}. No older public release to upgrade.")
        return None

    if sys.platform == "darwin":
        arch = {"arm64": "arm64", "x86_64": "x64"}[platform.machine()]
        filename = f"DrawingStudio-Setup-macOS-{arch}.zip"
    else:
        filename = "DrawingStudio-Setup-Windows-x64.exe"
    asset = next((item for item in release["assets"] if item["name"] == filename), None)
    if asset is None:
        raise RuntimeError(f"The public release is missing {filename}.")
    path = f"downloads/{release['tag_name']}/{filename}"
    if asset["browser_download_url"] != path:
        raise RuntimeError("The public installer URL did not match the release manifest.")
    package = work / filename
    checksum = hashlib.sha256()
    with urlopen(base + path, timeout=120) as response, package.open("wb") as output:
        while chunk := response.read(1024 * 1024):
            output.write(chunk)
            checksum.update(chunk)
    if package.stat().st_size != asset["size"] or checksum.hexdigest() != asset["sha256"]:
        raise RuntimeError("The previous public installer did not match its checksum.")
    print(f"Verified the public V{previous} installer for the upgrade test.")
    if sys.platform == "darwin":
        subprocess.run(["ditto", "-x", "-k", str(package), str(work)], check=True)
        [package] = work.glob("DrawingStudio-*-Installer.app")
    return package


def run(root, repository, project, native=False, published_site=None):
    verify_updater_waits_for_exit()
    expected = json.loads((DESKTOP.parent / "package.json").read_text(encoding="utf-8"))["version"]
    if published_site:
        with tempfile.TemporaryDirectory(prefix="Drawing Studio public installer ") as directory:
            package = published_installer(published_site, expected, Path(directory))
            if package is None:
                return
            install_package(package, root)
    command = "DrawingStudioMaintenance"
    updater = (
        root / f"{command}.app" / "Contents" / "MacOS" / command
        if sys.platform == "darwin" else root / f"{command}.exe"
    )
    channel = [str(updater), "--set-temp-repository", repository.resolve().as_uri()]
    result = subprocess.run([*channel, "check-updates"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, check=True, timeout=120)
    if available_version(result.stdout) != expected:
        raise RuntimeError("The maintenance tool did not find the expected version.\n" + result.stdout)
    install_and_verify_relaunch(channel, expected, native)
    if native:
        browser_runtime = next((path for path in root.rglob("*") if
                                any(name in path.name.lower() for name in ("qtwebengine", "chromium", "webview2"))), None)
        if browser_runtime:
            raise RuntimeError(f"The upgraded installation still contains {browser_runtime.name}.")
        with tempfile.TemporaryDirectory(prefix="Drawing Studio native update ") as directory:
            report = Path(directory) / "updated-app.json"
            args = ["--project-in", str(project.resolve())] if project else []
            subprocess.run([str(installed_app(root)), "--self-test", str(report), *args], check=True, timeout=240)
            if not report.is_file():
                raise RuntimeError("The updated native app did not write its test report.")
        return
    subprocess.run([
        sys.executable, str(DESKTOP / "test_run.py"), "--app", str(installed_app(root)), "--project-in", str(project),
    ], check=True)


def install_and_verify_relaunch(channel, expected, native=False):
    environment = dict(os.environ)
    if not native:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            endpoint = f"127.0.0.1:{listener.getsockname()[1]}"
        environment.update(QTWEBENGINE_REMOTE_DEBUGGING=endpoint, STUDIO_CDP="http://" + endpoint)
    with tempfile.TemporaryDirectory(prefix="Drawing Studio update test ") as directory:
        marker = Path(directory) / "native-relaunch.json"
        if native:
            environment.update(STUDIO_NATIVE_UPDATE_TEST=str(marker))
        controller = Path(directory) / "update-test.qs"
        controller.write_text("""
function Controller() { installer.autoRejectMessageBoxes(); }
Controller.prototype.IntroductionPageCallback = function() { gui.clickButton(buttons.NextButton); };
Controller.prototype.ComponentSelectionPageCallback = function() { gui.clickButton(buttons.NextButton); };
Controller.prototype.LicenseAgreementPageCallback = function() {
    gui.currentPageWidget().AcceptLicenseRadioButton.checked = true;
    gui.clickButton(buttons.NextButton);
};
Controller.prototype.ReadyForInstallationPageCallback = function() { gui.clickButton(buttons.CommitButton); };
""", encoding="utf-8")
        # Windows IFW relaunches itself from a shared console. Start the GUI without a
        # console so we can wait for it with its normal automatic progress behavior.
        flags = subprocess.DETACHED_PROCESS if sys.platform == "win32" else 0
        subprocess.run([*channel, "--updater", "--script", str(controller)],
                       env=environment, creationflags=flags, check=True, timeout=600)
        if native:
            deadline = time.monotonic() + 75
            while not marker.is_file() and time.monotonic() < deadline:
                time.sleep(0.1)
            if not marker.is_file() or json.loads(marker.read_text(encoding="utf-8")) != expected:
                raise RuntimeError("The updater did not reopen the expected native application version.")
            print("The updater reopened the browser-free Drawing Studio.")
            return
        subprocess.run(["node", "-e", """
const { openWorkspace, runWorkspaceTest } = require('./tests/workspace-backend.cjs');
const assert = require('node:assert/strict');
runWorkspaceTest((async () => {
  const { page } = await openWorkspace();
  try {
    await page.waitForFunction(() => typeof window.studioWindow?.quit === 'function');
    assert.equal(await page.locator('#appVersion').textContent(), 'V' + process.argv[1]);
    console.log('The updater reopened Drawing Studio.');
  } finally {
    await page.evaluate(() => window.studioWindow?.quit()).catch(() => {});
  }
})());
""", expected], cwd=DESKTOP.parent, env=environment, check=True, timeout=75)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--repository", type=Path, default=DESKTOP / "dist" / "updates")
    parser.add_argument("--project", type=Path)
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--published-site", help="Install the current public build before testing the update")
    args = parser.parse_args()
    if not args.native and not args.project:
        parser.error("--project is required for the web workspace")
    run(args.root.resolve(), args.repository, args.project, args.native, args.published_site)
