"""Real crashes of small native programs, seen by the debugger. Only for Windows, where the C++
compiler of Visual Studio or of MinGW has to be there."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from flowcodr import debugger, toolchain

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")

CODE = """#include <windows.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <stdexcept>

struct Hub { int values[4]; int* last; };

__declspec(noinline) int Read(Hub* hub, int index)
{
    return hub->last[index];
}

__declspec(noinline) int Record(Hub* hub, int value)
{
    OutputDebugStringA("recording\\n");
    int sum = Read(hub, value) + 1;
    return sum * 2;
}

__declspec(noinline) void Open(int port)
{
    if (port > 0)
        throw std::runtime_error("no device");
}

int main(int count, char** words)
{
    Hub hub{};
    std::fprintf(stderr, "text of the program\\n");
    const char* what = count > 1 ? words[1] : "";
    if (!std::strcmp(what, "null")) return Record(&hub, 4);
    if (!std::strcmp(what, "throw")) Open(count);
    if (!std::strcmp(what, "wait")) Sleep(60000);
    if (!std::strcmp(what, "caught"))
    {
        try { Open(count); } catch (const std::exception&) { return 5; }
    }
    return 3;
}
"""
READ, RECORD, OPEN = 11, 17, 24


def _compiled(folder: Path, bits: int) -> Path | None:
    source, program = folder / "hub.cpp", folder / f"hub{bits}.exe"
    source.write_text(CODE)
    kind = "x64" if bits == 64 else "x86"
    for studio in toolchain.installed():
        script = studio.folder / "VC/Auxiliary/Build/vcvarsall.bat"
        if not script.is_file():
            continue
        batch = folder / f"build{bits}.cmd"
        batch.write_text(
            f'@call "{script}" {kind} >nul\n'
            f'@cl /nologo /EHsc /O2 /Zi /MT /Fe"{program}" /Fd"{program}.pdb" "{source}" '
            f"/link /DEBUG /OPT:REF\n"
        )
        subprocess.run(["cmd", "/d", "/c", str(batch)], cwd=folder, capture_output=True)
        if program.is_file():
            return program
    # what somebody compiled before, for computers without Visual Studio
    ready = os.environ.get("FLOWCODR_CRASH_SAMPLES")
    if ready and (Path(ready) / program.name).is_file():
        return Path(shutil.copy(Path(ready) / program.name, program))
    return None


@pytest.fixture(scope="module", params=[64, 32])
def program(request, tmp_path_factory):
    found = _compiled(tmp_path_factory.mktemp(f"crash{request.param}"), request.param)
    if found is None:
        pytest.skip(f"no compiler for {request.param} bits")
    return found


def watched(program: Path, *words, stop=False, tmp_path=None):
    """Every answer of the watching process, and what the program wrote."""
    order = {
        "command": [str(program), *words],
        "folder": str(program.parent),
        "env": dict(os.environ),
        "console": False,
        "dump": str(tmp_path / "hub.dmp") if tmp_path else "",
    }
    process = subprocess.Popen(
        debugger.command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    process.stdin.write(json.dumps(order).encode() + b"\n")
    process.stdin.flush()
    found = {}
    for line in process.stdout:
        answer = json.loads(line)
        found |= answer
        if stop and "started" in answer:
            process.stdin.write(b"stop\n")
            process.stdin.flush()
    text = process.stderr.read().decode()
    for stream in (process.stdin, process.stdout, process.stderr):
        stream.close()
    process.wait(30)
    return found, text


def calls(found, program):
    own = [f for f in found["crash"]["frames"] if f["module"].casefold() == program.name]
    return [(f["function"], Path(f["path"]).name, f["line"]) for f in own if f["path"]]


def test_a_crash_with_all_calls(program, tmp_path):
    found, text = watched(program, "null", tmp_path=tmp_path)
    crash = found["crash"]
    assert crash["code"] == found["ended"] == 0xC0000005 and crash["parameters"] == [0, 16]
    first, second, *_ = calls(found, program)
    assert first == ("Read", "hub.cpp", READ) and second[:2] == ("Record", "hub.cpp")
    assert second[2] in (RECORD, RECORD + 1), "the line of the call, or what the optimizer made"
    assert "main" in [name for name, _, _ in calls(found, program)]
    assert text.strip() == "text of the program" and found["line"] == "recording"
    assert (tmp_path / "hub.dmp").read_bytes()[:4] == b"MDMP"


def test_an_exception_that_nobody_catches(program):
    found, _ = watched(program, "throw")
    if "crash" not in found:
        pytest.skip("this compiler ends the program without an exception of Windows")
    assert found["crash"]["details"] == ["std::runtime_error: no device"]
    assert ("Open", "hub.cpp", OPEN) in calls(found, program)


def test_what_a_program_handles_is_its_own_matter(program):
    found, _ = watched(program, "caught")
    assert "crash" not in found and found["ended"] == 5
    found, _ = watched(program)
    assert "crash" not in found and found["ended"] == 3


def test_stop(program):
    found, _ = watched(program, "wait", stop=True)
    assert found["ended"] == 1 and "crash" not in found


def test_a_program_that_is_missing(tmp_path):
    found, _ = watched(tmp_path / "gone.exe")
    assert found["failed"] == 2 and found["text"]


def test_an_address_gets_its_function(program):
    found, _ = watched(program, "null")
    frame = found["crash"]["frames"][0]
    place = debugger.place_of(str(program), frame["offset"])
    assert place is not None and (place.function, place.line) == ("Read", READ)
    nothing = debugger.place_of(str(program.with_name("gone.dll")), 16)
    assert nothing is None or not nothing.function
