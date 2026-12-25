"""Package the local dashboard without copying personal settings or browsers."""

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parent
NAME = "UkrainePassportChecker"
WEB_FOLDERS = ("templates", "static")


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


def build_executable() -> Path:
    if sys.platform != "win32":
        raise SystemExit("Run the Windows build on Windows.")

    dist = ROOT / "dist"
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
        icon = ROOT / "app.ico"
        if icon.is_file():
            command.extend(["--icon", str(icon), "--add-data", f"{icon};."])
        subprocess.run([*command, str(ROOT / "gui_app.py")], cwd=ROOT, check=True)
        executable = Path(stage) / target.name
        verify_bundle(executable)
        executable.replace(target)
    return target


if __name__ == "__main__":
    print(f"Built {build_executable()}")
