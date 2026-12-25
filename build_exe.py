"""Package the local dashboard without copying personal settings or browsers."""

import hashlib
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parent
NAME = "UkrainePassportChecker"
WEB_FOLDERS = ("templates", "static")
SDK_VERSION = "1.0.4443.33"
SDK_HASH = "a570cb0767db31c525040c4f889aa32cedbd71ff92d5fc2e0e98b85f9530d44b"
SDK_FILES = (
    "lib/net462/Microsoft.Web.WebView2.Core.dll",
    "lib/net462/Microsoft.Web.WebView2.WinForms.dll",
    "runtimes/win-x64/native/WebView2Loader.dll",
    "LICENSE.txt",
)


def build_window() -> list[Path]:
    """Build the small WinForms host using Microsoft's pinned WebView2 SDK."""
    target = ROOT / "build" / "webview"
    target.mkdir(parents=True, exist_ok=True)
    sdk = target.parent / f"Microsoft.Web.WebView2.{SDK_VERSION}.nupkg"
    if not sdk.exists():
        with urlopen(
            f"https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/{SDK_VERSION}/{sdk.name.lower()}",
            timeout=60,
        ) as response:
            sdk.write_bytes(response.read())
    if hashlib.sha256(sdk.read_bytes()).hexdigest() != SDK_HASH:
        raise RuntimeError("The WebView2 SDK checksum did not match.")
    with ZipFile(sdk) as package:
        libraries = []
        for name in SDK_FILES:
            library = target / Path(name).name
            library.write_bytes(package.read(name))
            libraries.append(library)
    executable = target / "PassportWindow.exe"
    compiler = (
        Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    )
    subprocess.run(
        [
            str(compiler),
            "/nologo",
            "/target:winexe",
            "/platform:x64",
            "/codepage:65001",
            f"/out:{executable}",
            "/reference:System.dll,System.Core.dll,System.Web.Extensions.dll,System.Drawing.dll,System.Windows.Forms.dll",
            f"/reference:{libraries[0]}",
            f"/reference:{libraries[1]}",
            str(ROOT / "PassportWindow.cs"),
        ],
        check=True,
    )
    return [executable, *libraries]


def verify_bundle(executable: Path) -> None:
    """Check the dashboard, browser dependencies and excluded data before release."""
    archive = CArchiveReader(str(executable))
    modules = archive.open_embedded_archive("PYZ.pyz").toc
    if "flask" not in modules or "playwright.sync_api" not in modules:
        raise RuntimeError(
            "Install Flask and Playwright before building the dashboard."
        )
    files = {Path(name) for name in archive.toc}
    for folder in WEB_FOLDERS:
        if not any(file.parts[0] == folder for file in files):
            raise RuntimeError(f"The executable lacks dashboard files in {folder}.")
    required = {
        Path("webview/PassportWindow.exe"),
        *(Path("webview") / Path(name).name for name in SDK_FILES),
        Path("playwright/driver/node.exe"),
        Path("playwright/driver/package/cli.js"),
    }
    missing = required - files
    if missing:
        raise RuntimeError(f"The executable lacks Playwright files: {missing}")
    if not any(file.match("win32crypt*.pyd") for file in files):
        raise RuntimeError("The executable lacks Windows data protection support.")
    if any(
        ".local-browsers" in file.parts
        or file.name == "config.json"
        or file.suffix in {".dpapi", ".state", ".log"}
        for file in files
    ):
        raise RuntimeError("The executable contains local settings or browser files.")


def build_executable(*, output=None) -> Path:
    if sys.platform != "win32":
        raise SystemExit("Run the Windows build on Windows.")

    dist = output or ROOT / "dist"
    dist.mkdir(exist_ok=True)
    build = ROOT / "build"
    build.mkdir(exist_ok=True)
    target = dist / f"{NAME}.exe"
    # Only replace the existing executable after the new build passes verification.
    with TemporaryDirectory(dir=build, prefix="dashboard-") as stage:
        command = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--onefile",
            "--windowed",
            "--noupx",
            "--name",
            NAME,
            "--distpath",
            stage,
            "--workpath",
            str(Path(stage) / "work"),
            "--specpath",
            stage,
            "--hidden-import",
            "flask",
            "--hidden-import",
            "playwright.sync_api",
            "--hidden-import",
            "win32crypt",
            "--hidden-import",
            "pywintypes",
        ]
        for folder in WEB_FOLDERS:
            command.extend(["--add-data", f"{ROOT / folder};{folder}"])
        for asset in build_window():
            command.extend(["--add-data", f"{asset};webview"])
        icon = ROOT / "app.ico"
        if icon.is_file():
            command.extend(["--icon", str(icon), "--add-data", f"{icon};."])
        subprocess.run([*command, str(ROOT / "gui_app.py")], cwd=ROOT, check=True)
        executable = Path(stage) / target.name
        verify_bundle(executable)
        executable.replace(target)
    return target


if __name__ == "__main__":
    if sys.argv[1:] == ["--browser-only"]:
        print(f"Built {build_window()[0]}")
    else:
        print(f"Built {build_executable()}")
