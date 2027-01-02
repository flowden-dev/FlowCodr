"""Per-user install and removal from a source checkout.

Run through Setup-Windows.cmd (install or update) or Uninstall-Windows.cmd.
"""

import argparse
import os
import shutil
import struct
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def local_folder() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData/Local"))


def data_directory() -> Path:
    return local_folder() / "FlowCodr"


def legacy_directories() -> list[Path]:
    """Where earlier versions, called Patch2Repo and Patch to Repo, were installed."""
    return [local_folder() / name for name in ("Patch2Repo", "PatchToRepo")]


def check_python() -> None:
    if (
        os.name != "nt"
        or not (3, 11) <= sys.version_info[:2] < (3, 14)
        or struct.calcsize("P") != 8
    ):
        raise SystemExit(
            "Windows and Python 3.11–3.13 x64 are required. Python 3.12 x64 is recommended."
        )
    if "WindowsApps" in sys.executable or "PythonSoftwareFoundation" in sys.base_prefix:
        raise SystemExit(
            "This is the Microsoft Store Python. It keeps new files in a private folder that "
            "Explorer cannot start. Install Python from python.org and run setup again."
        )


def runtime_works(python: Path) -> bool:
    if not python.is_file():
        return False
    try:
        result = subprocess.run(
            [str(python), "-c", "import sys; print(sys.version_info[:2])"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and result.stdout.strip() == str(sys.version_info[:2]).encode()


def remove_tree(folder: Path) -> bool:
    """Delete a folder unless a running program still uses files inside it."""
    if not folder.exists():
        return True
    staging = folder.with_name(folder.name + ".removing")
    shutil.rmtree(staging, ignore_errors=True)
    try:
        folder.rename(staging)
    except OSError:
        return False
    shutil.rmtree(staging, ignore_errors=True)
    return True


def wait_for(pid: str | None, seconds: int = 60) -> None:
    """Wait for the end of the FlowCodr that started this setup to update itself."""
    if not (pid or "").isdigit():
        return
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    # 0x100000 is the right to wait for it
    handle = kernel.OpenProcess(0x100000, False, int(pid))
    if not handle:
        return
    print("Waiting for FlowCodr to close...")
    kernel.WaitForSingleObject(handle, seconds * 1000)
    kernel.CloseHandle(handle)


def start(runtime: Path) -> None:
    subprocess.Popen([str(runtime / "Scripts/pythonw.exe"), "-m", "flowcodr"])


def install() -> int:
    runtime = data_directory() / "runtime"
    updating = os.environ.pop("FLOWCODR_WAIT_FOR", None)
    wait_for(updating)
    python = runtime / "Scripts/python.exe"
    if not runtime_works(python):
        if runtime.exists() and not remove_tree(runtime):
            raise SystemExit("Close FlowCodr, then run setup again.")
        print("Creating a private Python environment...")
        venv.EnvBuilder(with_pip=True).create(runtime)
    print("Installing FlowCodr and its dependencies...")
    result = subprocess.run([str(python), "-m", "pip", "install", "--upgrade", str(ROOT)])
    if result.returncode:
        if updating:
            # the earlier version is still there, and the user was in the middle of something
            start(runtime)
        raise SystemExit(
            "Installation failed. Close FlowCodr if it is open, check the internet "
            "connection, and run setup again."
        )
    subprocess.run([str(python), "-m", "flowcodr", "--install-menu"], check=True)
    retire_legacy()
    start(runtime)
    print("Installed. Right-click a patch, a ZIP bundle or a folder and choose")
    print("Open with FlowCodr. On Windows 11 it is under Show more options.")
    return 0


def retire_legacy() -> None:
    """Remove the program files of earlier versions. Their settings and recovery copies
    move into the new folder the first time FlowCodr starts."""
    for legacy in legacy_directories():
        parts = [legacy / name for name in ("runtime", "applications")]
        if not all([remove_tree(part) for part in parts]):
            print(f"{legacy.name} is still open, so its program files stay in {legacy}.")
            print("Close it and run setup again to remove them.")


def uninstall(purge: bool) -> int:
    sys.path.insert(0, str(ROOT / "src"))
    from flowcodr.integration import uninstall_menu

    folders = [data_directory(), *legacy_directories()]
    staged = []
    for folder in folders:
        for name in ("runtime", "applications"):
            source = folder / name
            if not source.exists():
                continue
            target = folder / f".{name}.removing"
            shutil.rmtree(target, ignore_errors=True)
            try:
                source.rename(target)
            except OSError as exc:
                for original, moved in staged:
                    moved.rename(original)
                raise SystemExit("FlowCodr is still running. Close it and run this again.") from exc
            staged.append((source, target))
    uninstall_menu()
    for _original, moved in staged:
        shutil.rmtree(moved, ignore_errors=True)
    print("Removed the Explorer menu, Start menu shortcuts and installed program files.")
    if not purge and sys.stdin.isatty():
        answer = input("Also delete settings and recovery copies? [y/N] ").strip().lower()
        purge = answer in ("y", "yes")
    for folder in folders:
        if not folder.exists():
            continue
        if purge:
            if not remove_tree(folder):
                raise SystemExit(f"Could not delete {folder}. Close programs using it and retry.")
            print(f"Deleted {folder}.")
        else:
            print(f"Kept settings and recovery copies in {folder}.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uninstall", action="store_true", help="remove the installation")
    parser.add_argument("--purge", action="store_true", help="also delete settings and backups")
    args = parser.parse_args()
    check_python()
    return uninstall(args.purge) if args.uninstall else install()


if __name__ == "__main__":
    raise SystemExit(main())
