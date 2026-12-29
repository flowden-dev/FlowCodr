"""Stands in for MSBuild in tests and demo pictures. It reads real solutions and projects,
compiles nothing, and prints what the Microsoft tools would print.

What happens to a source file depends on its text:
    #error TEXT          the file does not compile
    WARN(TEXT)           the file has a warning
    TAKE_MEMORY(MB)      the compiler needs that much memory
    TAKE_TIME(SECONDS)   the compiler needs that long
The pictures need code that looks real, so MSBUILD_STANDIN can name mistakes as JSON:
    {"File.cpp": [["text in the line", "error C2065", "message"]]}
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from flowcodr.solution import read  # noqa: E402
from flowcodr.vcxproj import ProjectFile  # noqa: E402

EAT = "import sys,time\nb=[]\nfor _ in range(int(sys.argv[1])//10):\n b.append(b'x'*10485760)\n time.sleep(.004)\ntime.sleep(.4)"


def say(text: str):
    sys.stdout.buffer.write((text + "\r\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def main(arguments: list[str]) -> int:
    options = [a for a in arguments if a.startswith(("-", "/"))]
    solution = read(Path(next(a for a in arguments if not a.startswith("-"))))
    values = dict(a[3:].split("=", 1) for a in options if a.startswith("-p:"))
    target = next(a[3:] for a in options if a.startswith("-t:"))
    mode = solution.find_mode(f"{values['Configuration']}|{values['Platform']}")
    if mode is None:
        say("MSBUILD : error MSB4126: The specified solution configuration is invalid.")
        return 1
    log = next((a.split("LogFile=")[1].split(";")[0] for a in options if "LogFile=" in a), "")
    order = sorted(solution.built(mode), key=lambda pair: "lib" not in pair[0].name.casefold())
    for project, chosen in order:
        if not build(solution, project, chosen, target, int(values.get("CL_MPCount", 1))):
            return finish(log, 1)
    return finish(log, 0)


def finish(log: str, code: int) -> int:
    if log:
        Path(log).write_text(f"\ufeffBuild {'FAILED' if code else 'succeeded'}.\n", "utf-8")
    return code


def build(solution, project, mode, target: str, jobs: int) -> bool:
    file = ProjectFile.read(project.path)
    out = solution.path.parent / "build" / mode.configuration
    objects = out / "obj" / project.name
    if target in ("Clean", "Rebuild"):
        for old in objects.glob("*.obj") if objects.is_dir() else ():
            old.unlink()
        (out / f"{project.name}.exe").unlink(missing_ok=True)
        if target == "Clean":
            return True
    objects.mkdir(parents=True, exist_ok=True)
    due = []
    for name in file.sources():
        source = project.path.parent.joinpath(*name.replace("\\", "/").split("/"))
        result = objects / (source.stem + ".obj")
        if not source.is_file():
            say(f"c1xx : fatal error C1083: Cannot open source file: '{name}' [{project.path}]")
            return False
        newest = max(p.stat().st_mtime for p in (source, *headers(source)))
        if not result.is_file() or result.stat().st_mtime < newest:
            due.append((source, result))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        fine = list(pool.map(lambda pair: compile_one(project, *pair), due))
    if not all(fine):
        return False
    target_file = out / f"{project.name}.exe"
    if due or not target_file.is_file():
        target_file.write_bytes(b"MZ" + str(time.time()).encode())
        say(f"  {project.path.name} -> {target_file}")
    return True


def headers(source: Path) -> list[Path]:
    names = re.findall(r'#include "([^"]+)"', source.read_text("utf-8", "replace"))
    return [p for p in (source.parent / name for name in names) if p.is_file()]


def compile_one(project, source: Path, result: Path) -> bool:
    say(f"  {source.name}")
    fine = True
    mistakes = json.loads(os.environ.get("MSBUILD_STANDIN", "{}"))
    for path in (*headers(source), source):
        for number, line in enumerate(path.read_text("utf-8", "replace").splitlines(), 1):
            for needle, kind, text in mistakes.get(path.name, ()):
                if needle in line:
                    column = line.index(needle) + 1
                    say(f"{path}({number},{column}): {kind}: {text} [{project.path}]")
                    fine = fine and kind.startswith("warning")
            if match := re.match(r"\s*#error (.*)", line):
                say(f"{path}({number},1): fatal error C1189: #error:  {match[1]} [{project.path}]")
                fine = False
            elif match := re.search(r"WARN\((.*?)\)", line):
                say(f"{path}({number},5): warning C4244: {match[1]} [{project.path}]")
            elif match := re.search(r"TAKE_TIME\(([\d.]+)\)", line):
                time.sleep(float(match[1]))
            elif match := re.search(r"TAKE_MEMORY\((\d+)\)", line):
                subprocess.run([sys.executable, "-c", EAT, match[1]], check=False)
    if fine:
        result.write_bytes(b"")
    return fine


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
