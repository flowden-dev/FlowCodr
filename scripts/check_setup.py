"""Install, update and remove the program with the scripts that users start. Only for CI, because
it deletes every setting in the end."""

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("LOCALAPPDATA", "")) / "FlowCodr"
PYTHON = DATA / "runtime/Scripts/python.exe"
MENU = "from flowcodr.integration import installed_kinds; print(*installed_kinds())"


def script(name: str, *args: str, **env: str) -> subprocess.Popen:
    """As a double click on it, with nobody there to press a key."""
    return subprocess.Popen(
        ["cmd.exe", "/d", "/c", f".\\{name}", *args],
        cwd=ROOT,
        env=os.environ | env,
        stdin=subprocess.DEVNULL,
    )


def check(what: str, good: bool) -> None:
    print(f"{'passed' if good else 'FAILED'}  {what}", flush=True)
    if not good:
        raise SystemExit(1)


def open_windows() -> list[int]:
    query = (
        "Get-CimInstance Win32_Process -Filter \"Name = 'pythonw.exe'\" | "
        "Where-Object CommandLine -Like '*-m flowcodr*' | ForEach-Object ProcessId"
    )
    command = ["powershell.exe", "-NoProfile", "-Command", query]
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    return [int(line) for line in result.stdout.split()]


def opened() -> list[int]:
    """The window comes up after the script has ended."""
    for _ in range(30):
        if found := open_windows():
            return found
        time.sleep(1)
    return []


def close(windows: list[int]) -> None:
    for number in windows:
        subprocess.run(["taskkill", "/F", "/PID", str(number)], check=False)
    while open_windows():
        time.sleep(0.5)


def asked(*args: str) -> str:
    return subprocess.run([str(PYTHON), *args], capture_output=True, text=True).stdout.strip()


def main() -> int:
    if os.name != "nt" or os.environ.get("CI") != "true":
        raise SystemExit("This is for the Windows machines of CI.")
    check("nothing is installed", not DATA.exists())
    check("setup", script("Setup-Windows.cmd").wait(900) == 0)
    version = asked("-m", "flowcodr", "--version")
    check(f"version {version}", bool(version))
    check("menu of the Explorer", asked("-c", MENU) == "files archives folders")
    windows = opened()
    check("the window opens", bool(windows))
    time.sleep(5)
    check("the window stays open", bool(open_windows()))

    # an update that the program starts itself waits until it is closed
    update = script("Setup-Windows.cmd", FLOWCODR_WAIT_FOR=str(windows[0]))
    time.sleep(5)
    check("the update waits", update.poll() is None)
    close(open_windows())
    check("update", update.wait(900) == 0)
    check("the window opens again", bool(opened()))

    close(open_windows())
    check("removal", script("Uninstall-Windows.cmd", "--purge").wait(300) == 0)
    check("nothing is left", not DATA.exists())
    return 0


if __name__ == "__main__":
    sys.exit(main())
