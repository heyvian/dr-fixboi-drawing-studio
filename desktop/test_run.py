"""Exercise the desktop workspace in a disposable profile against an installed app or source."""
import argparse
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def close_app(app, env):
    if app.poll() is not None:
        return
    try:
        subprocess.run(["node", "-e", """
const { openWorkspace, runWorkspaceTest } = require('./tests/workspace-backend.cjs');
runWorkspaceTest((async () => {
  const { page } = await openWorkspace();
  await page.evaluate(() => window.studioWindow.quit());
})());
"""], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=10)
        app.wait(timeout=10)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        if app.poll() is None:
            app.terminate()
            try:
                app.wait(timeout=10)
            except subprocess.TimeoutExpired:
                app.kill()
                app.wait()


def run(args):
    with tempfile.TemporaryDirectory(prefix="drawing-studio-desktop-test-") as directory:
        profile = Path(directory)
        downloads = profile / "downloads"
        downloads.mkdir()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            endpoint = f"127.0.0.1:{listener.getsockname()[1]}"
        env = os.environ.copy()
        env.update({
            "QTWEBENGINE_REMOTE_DEBUGGING": endpoint,
            "STUDIO_CDP": "http://" + endpoint,
            "STUDIO_TEST_DOWNLOADS": str(downloads),
            "STUDIO_TEST_PROFILE": str(profile),
        })
        if sys.platform == "linux":
            for variable in ("XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
                env[variable] = str(profile)
        if args.project_in:
            env["STUDIO_PROJECT_IN"] = str(args.project_in.resolve())
            env["STUDIO_TEST_NATIVE_OPEN"] = "1"
        if args.project_out:
            env["STUDIO_PROJECT_OUT"] = str(args.project_out.resolve())
        if args.bench_out:
            env["STUDIO_BENCH_OUT"] = str(args.bench_out.resolve())
        if args.rhino_link:
            fixture = profile / "Watched.3dm"
            subprocess.run(["node", "tests/rhino-link.test.cjs", "--prepare", str(fixture)], cwd=ROOT, env=env, check=True)
            env["STUDIO_RHINO_WATCH_PATH"] = str(fixture)
        if sys.platform == "linux" and not os.environ.get("DISPLAY"):
            env["QT_QPA_PLATFORM"] = "offscreen"
        command = [str(args.app.resolve())] if args.app else [sys.executable, str(ROOT / "desktop/main.py")]
        command.extend(["--test-download-directory", str(downloads)])
        if args.project_in:
            command.append(str(args.project_in.resolve()))
        if args.rhino_link:
            command.append(str(fixture))
        with (profile / "studio.log").open("w+", encoding="utf-8", errors="replace") as log:
            app = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
            try:
                suite = ("tests/feedback-ui.cjs" if args.feedback else
                         "tests/rhino-link.test.cjs" if args.rhino_link else "tests/desktop-parity.cjs")
                subprocess.run(["node", suite], cwd=ROOT, env=env, check=True, timeout=360)
                if args.bench_out:
                    subprocess.run(["node", "tests/benchmark.cjs"], cwd=ROOT, env=env, check=True, timeout=600)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                log.seek(0)
                print(log.read()[-10000:], file=sys.stderr)
                raise
            finally:
                close_app(app, env)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", type=Path)
    parser.add_argument("--project-in", type=Path)
    parser.add_argument("--project-out", type=Path)
    parser.add_argument("--bench-out", type=Path)
    suite = parser.add_mutually_exclusive_group()
    suite.add_argument("--rhino-link", action="store_true")
    suite.add_argument("--feedback", action="store_true")
    run(parser.parse_args())
