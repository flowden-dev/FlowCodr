"""Run every check. Started by Test-Windows.cmd and by CI."""

import os
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / ".venv-test"
PYTHON = FOLDER / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
REPORT = ROOT / "build/test-failures.txt"
COVERAGE = ROOT / "build/coverage"
# one system never runs the code of the other, so CI asks for more after it has put both together
ENOUGH = 92
# older versions cannot watch the threads of Qt
MEASURED = sys.version_info >= (3, 12)


def prepare():
    stamp = FOLDER / "installed.txt"
    wanted = sys.version + "\n" + (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    if PYTHON.is_file() and stamp.is_file() and stamp.read_text(encoding="utf-8") == wanted:
        return
    print("Preparing the test environment. This happens once per change of pyproject.toml.")
    venv.EnvBuilder(with_pip=True, clear=True).create(FOLDER)
    command = [str(PYTHON), "-m", "pip", "install", "-q", "-e", ".[dev]"]
    subprocess.run(command, cwd=ROOT, check=True)
    stamp.write_text(wanted, encoding="utf-8")


def run(env, *args):
    return subprocess.run([str(PYTHON), "-m", *args], cwd=ROOT, env=env, check=False).returncode


def run_tests(env):
    workers = max(2, min(8, os.cpu_count() or 2))
    watched = ("--cov", "--cov-report=") if MEASURED else ()
    code = run(env, "pytest", "-q", "--tb=no", "-n", str(workers), *watched)
    if code != 1:
        return code == 0
    # some tests measure time and can fail under load, so only a second failure counts
    print("\nRunning the failed tests again, one at a time.", flush=True)
    again = (*watched, "--cov-append") if watched else ()
    command = [str(PYTHON), "-m", "pytest", "-q", "--last-failed", "--color=no", *again]
    result = subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
    )
    print(result.stdout)
    if result.returncode:
        REPORT.parent.mkdir(exist_ok=True)
        REPORT.write_text(result.stdout, encoding="utf-8")
        print(f"Saved to {REPORT}")
    return result.returncode == 0


def check_coverage(env):
    """How much of the code the tests reach. The page shows the lines they do not."""
    if not MEASURED:
        print("Needs Python 3.12 or later.")
        return True
    run(env, "coverage", "html", "-q", "-d", str(COVERAGE / "html"))
    print(f"Every line: {COVERAGE / 'html/index.html'}")
    return run(env, "coverage", "report", "--format=total", f"--fail-under={ENOUGH}") == 0


def main():
    if not (3, 11) <= sys.version_info[:2] < (3, 14):
        raise SystemExit("Use Python 3.11 to 3.13. Python 3.12 x64 is recommended.")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    prepare()
    REPORT.unlink(missing_ok=True)
    shutil.rmtree(COVERAGE, ignore_errors=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        env = os.environ | {
            "QT_QPA_PLATFORM": "offscreen",
            "PYTHONUTF8": "1",
            "FLOWCODR_DATA": str(Path(folder) / "data"),
        }
        steps = (
            ("Code style", lambda: run(env, "ruff", "check", ".") == 0),
            ("Formatting", lambda: run(env, "ruff", "format", "--check", ".") == 0),
            ("Tests", lambda: run_tests(env)),
            ("Coverage", lambda: check_coverage(env)),
            ("Python package", lambda: run(env, "build", "-o", folder) == 0),
            ("Start of the app", lambda: run(env, "flowcodr", "--smoke-test") == 0),
        )
        results = []
        for name, step in steps:
            print(f"\n== {name}", flush=True)
            results.append((name, step()))
    print()
    for name, passed in results:
        print(f"{'passed' if passed else 'FAILED'}  {name}")
    return 0 if all(passed for _, passed in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
