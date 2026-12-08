"""Run the real installer and locate its executable in a disposable test install."""
import argparse
import subprocess
import sys
from pathlib import Path


def installer_executable(installer):
    if sys.platform == "darwin":
        programs = [path for path in (installer / "Contents" / "MacOS").iterdir() if path.is_file()]
        if len(programs) != 1:
            raise RuntimeError("Could not identify the macOS installer executable.")
        return programs[0]
    return installer


def installed_app(destination):
    if sys.platform == "darwin":
        return destination / "Drawing Studio.app" / "Contents" / "MacOS" / "Drawing Studio"
    return destination / "Drawing Studio" / "Drawing Studio.exe"


def install_package(installer, destination):
    subprocess.run([
        str(installer_executable(installer)), "--root", str(destination),
        "--accept-licenses", "--confirm-command", "install",
    ], check=True, timeout=600)
    app = installed_app(destination)
    if not app.is_file():
        raise RuntimeError("The installer completed without installing the expected application.")
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--skip-rhino-link", action="store_true")
    parser.add_argument("--native-report", type=Path)
    parser.add_argument("tester_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    distribution = Path(__file__).resolve().parent / "dist"
    if args.native_report:
        distribution = distribution / "native"
    matches = list(distribution.glob("DrawingStudio-*-Installer" + (".app" if sys.platform == "darwin" else ".exe")))
    if len(matches) != 1:
        parser.error("Build one installer with desktop/build.py before testing installation.")
    app = install_package(matches[0], args.root.resolve())
    test_args = args.tester_args[1:] if args.tester_args[:1] == ["--"] else args.tester_args
    if args.native_report:
        subprocess.run([str(app), "--self-test", str(args.native_report.resolve()), *test_args],
                       check=True, timeout=240)
        if not args.native_report.is_file():
            raise RuntimeError("The installed native application did not write its test report.")
        sys.exit(0)
    tester = Path(__file__).with_name("test_run.py")
    subprocess.run([sys.executable, str(tester), "--app", str(app), *test_args], check=True)
    if not args.skip_rhino_link:
        subprocess.run([sys.executable, str(tester), "--app", str(app), "--rhino-link"], check=True)
