"""Build the desktop application and optionally its Qt Installer Framework package."""
import argparse
import datetime
import json
import os
import plistlib
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlparse

DESKTOP = Path(__file__).resolve().parent
ROOT = DESKTOP.parent
BRAND = ROOT / "src/assets/share"
DIST = DESKTOP / "dist"
WORK = DESKTOP / "build"
APP = "Drawing Studio"
BUNDLE_ID = "com.drfixboi.drawingstudio"
VERSION = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["version"]
MANIFEST_ID = "com.drfixboi.drawingstudio"
MAC = sys.platform == "darwin"
WINDOWS = sys.platform == "win32"


def run(*command):
    subprocess.run([str(argument) for argument in command], cwd=ROOT, check=True)


def compile_native():
    from cmake import CMAKE_BIN_DIR

    native = DESKTOP / "native"
    output = WORK
    run("node", native / "make_sample.cjs", output / "optics.dat")
    run(sys.executable, native / "setup.py", "build_ext", "--build-lib", output, "--build-temp", output / "obj")
    cmake = Path(CMAKE_BIN_DIR) / ("cmake.exe" if WINDOWS else "cmake")
    options = []
    if source := os.getenv("STUDIO_OPENNURBS_SOURCE"):
        options.append(f"-DFETCHCONTENT_SOURCE_DIR_OPENNURBS={source}")
    run(cmake, "-S", native, "-B", output / "cad", "-DCMAKE_BUILD_TYPE=Release",
        f"-DPython_EXECUTABLE={sys.executable}", "-DCMAKE_POLICY_VERSION_MINIMUM=3.5", *options)
    jobs = str(min(6, os.cpu_count() or 2))
    run(cmake, "--build", output / "cad", "--target", "_brep_archive", "--config", "Release", "--parallel", jobs)
    run(cmake, "--install", output / "cad", "--prefix", output, "--config", "Release", "--component", "DrawingStudio")
    (output / "feedback-config.json").write_text(
        json.dumps({"origin": os.getenv("STUDIO_FEEDBACK_URL", "")}), encoding="utf-8")
    return output


def bundle(identity, native):
    WORK.mkdir(exist_ok=True)
    arguments = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed",
        "--name", APP, "--distpath", DIST, "--workpath", WORK / "pyinstaller", "--specpath", WORK,
        "--icon", BRAND / ("icon-512.png" if MAC else "favicon.ico"),
        "--add-data", f"{ROOT / 'package.json'}:.",
    ]
    if native:
        output = compile_native()
        entrypoint = DESKTOP / "native/main.py"
        arguments += [
            "--paths", DESKTOP, "--paths", output,
            "--add-data", f"{output / 'optics.dat'}:.", "--add-data", f"{BRAND}:src/assets/share",
            "--add-data", f"{output / 'feedback-config.json'}:.",
            "--add-data", f"{output / 'licenses'}:licenses",
            "--collect-all", "OCP", "--collect-all", "ifcopenshell", "--collect-submodules", "trimesh",
        ]
        for library in ("PySide6-Essentials", "shiboken6", "cadquery-ocp-novtk", "ifcopenshell", "rhino3dm"):
            arguments += ["--copy-metadata", library]
    else:
        run("npm.cmd" if WINDOWS else "npm", "run", "build:web")
        entrypoint = DESKTOP / "main.py"
        arguments += ["--add-data", f"{ROOT / '_site'}:_site"]
    if MAC:
        arguments += ["--osx-bundle-identifier", BUNDLE_ID]
        if identity:
            arguments += ["--codesign-identity", identity]
            if not native:
                arguments += ["--osx-entitlements-file", DESKTOP / "entitlements.plist"]
    run(*arguments, entrypoint)
    if native:
        browser_files = [p for p in DIST.rglob("*") if
                         any(token in p.name.lower() for token in ("qtwebengine", "chromium", "webview2"))]
        if browser_files:
            raise RuntimeError(f"The native application bundle includes a browser runtime: {browser_files[0]}")
    if MAC:
        app = DIST / f"{APP}.app"
        plist = app / "Contents" / "Info.plist"
        info = plistlib.loads(plist.read_bytes())
        info.update({
            "CFBundleDisplayName": APP,
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "CFBundleDocumentTypes": [{
                "CFBundleTypeName": "Drawing Studio Project",
                "CFBundleTypeRole": "Editor",
                "LSHandlerRank": "Owner",
                "LSItemContentTypes": [BUNDLE_ID + ".project"],
            }],
            "UTExportedTypeDeclarations": [{
                "UTTypeIdentifier": BUNDLE_ID + ".project",
                "UTTypeDescription": "Drawing Studio Project",
                "UTTypeConformsTo": ["public.data"],
                "UTTypeTagSpecification": {"public.filename-extension": ["fixboi"]},
            }],
        })
        plist.write_bytes(plistlib.dumps(info))
        if identity:
            sign_mac(app, identity, native)
        else:
            run("codesign", "--force", "--sign", "-", app)
        return app
    return DIST / APP


def sign_mac(app, identity, native):
    entitlements = [] if native else ["--entitlements", DESKTOP / "entitlements.plist"]
    run("codesign", "--force", "--options", "runtime", "--timestamp", "--sign", identity,
        *entitlements, app)
    run("codesign", "--verify", "--deep", "--strict", app)


def xml(file, root):
    ET.indent(root)
    ET.ElementTree(root).write(file, encoding="utf-8", xml_declaration=True)


def item(root, key, value):
    ET.SubElement(root, key).text = value


def installer(app, ifw, channel, repository_only=False, repository=None):
    if not (MAC or WINDOWS):
        raise ValueError("Installers are built on the Windows or macOS target.")
    if channel:
        parsed = urlparse(channel)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("The update channel must be an HTTPS repository URL.")
    config = WORK / "installer-config"
    config.mkdir(exist_ok=True)
    packages = WORK / "packages"
    package = packages / MANIFEST_ID
    data = package / "data" / app.name
    meta = package / "meta"
    meta.mkdir(parents=True, exist_ok=True)
    if data.exists():
        shutil.rmtree(data)
    shutil.copytree(app, data, dirs_exist_ok=True, symlinks=MAC)
    generated = ET.Element("Package")
    for key, value in {
        "DisplayName": APP, "Description": "Draw plans, sections, elevations and axonometrics from 3D models.",
        "Version": VERSION, "ReleaseDate": datetime.date.today().isoformat(), "Default": "true", "ForcedInstallation": "true",
    }.items():
        item(generated, key, value)
    shutil.copy(DESKTOP / "install.qs", meta / "install.qs")
    item(generated, "Script", "install.qs")
    xml(meta / "package.xml", generated)

    if channel or repository_only:
        repository = (repository or DIST / "updates").resolve()
        run(ifw / f"repogen{'.exe' if WINDOWS else ''}", "-p", packages, repository)
        if repository_only:
            return repository

    icon = BRAND / ("favicon.ico" if WINDOWS else "icon-512.png")
    if MAC:
        from PIL import Image
        icon = config / "studio.icns"
        with Image.open(BRAND / "icon-512.png") as image:
            image.save(icon)
    else:
        shutil.copy(icon, config / "studio.ico")
    shutil.copy(BRAND / "icon-512.png", config / "studio.png")
    generated = ET.Element("Installer")
    for key, value in {
        "Name": APP, "Version": VERSION, "Title": APP, "Publisher": "Dr. FixBoi",
        "TargetDir": "@ApplicationsDir@/Drawing Studio",
        "StartMenuDir": APP,
        "InstallerApplicationIcon": "studio",
        "InstallerWindowIcon": "studio.png",
        "MaintenanceToolName": "DrawingStudioMaintenance",
        "AllowNonAsciiCharacters": "true",
    }.items():
        item(generated, key, value)
    if channel:
        remote = ET.SubElement(ET.SubElement(generated, "RemoteRepositories"), "Repository")
        item(remote, "Url", channel)
        item(remote, "Enabled", "1")
    xml(config / "config.xml", generated)
    suffix = ".exe" if WINDOWS else ".app"
    target = DIST / f"DrawingStudio-{VERSION}-Installer{suffix}"
    identity = os.environ.get("STUDIO_MAC_SIGN_IDENTITY") if MAC else None
    signing_args = ["--sign", identity] if identity else []
    run(ifw / f"binarycreator{'.exe' if WINDOWS else ''}", "--offline-only", "-c", config / "config.xml",
        "-p", packages, *signing_args, target)
    return target


def main():
    global DIST, WORK
    parser = argparse.ArgumentParser()
    parser.add_argument("--ifw-bin", type=Path, help="Qt Installer Framework bin directory")
    parser.add_argument("--installer-only", action="store_true", help="Package an already built and signed app")
    parser.add_argument("--repository-only", action="store_true", help="Build the Qt update repository without an installer")
    parser.add_argument("--repository-dir", type=Path, help="Directory for the generated Qt update repository")
    parser.add_argument("--update-url", default=os.getenv("STUDIO_UPDATE_URL"))
    workspace = parser.add_mutually_exclusive_group()
    workspace.add_argument("--native", action="store_true", default=True, help="Build the native drawing workspace (default)")
    workspace.add_argument("--legacy-web-workspace", dest="native", action="store_false",
                           help="Build the former web workspace for regression comparisons")
    args = parser.parse_args()
    if args.native:
        DIST = DIST / "native"
        WORK.mkdir(exist_ok=True)
        WORK = WORK / "native"
    app = DIST / (f"{APP}.app" if MAC else APP)
    if not args.installer_only:
        app = bundle(os.getenv("STUDIO_MAC_SIGN_IDENTITY"), args.native)
    if args.ifw_bin:
        print(installer(app, args.ifw_bin, args.update_url, args.repository_only, args.repository_dir))
    else:
        print(app)


if __name__ == "__main__":
    main()
