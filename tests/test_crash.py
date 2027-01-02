"""What crashed programs say about themselves, in every form that is read."""

from pathlib import Path

import pytest

from flowcodr import windowslog
from flowcodr.crash import Crash, Frame, looks_crashed, managed_crash, python_crash, reason_of
from flowcodr.debugger import type_name

ROOT = Path("C:/code/hub")
PYTHON = """starting
Traceback (most recent call last):
  File "C:\\code\\hub\\main.py", line 30, in <module>
    main()
    ~~~~^^
  File "C:\\code\\hub\\hub\\core.py", line 12, in record
    return values[index]
           ~~~~~~^^^^^^^
IndexError: list index out of range
""".splitlines()


def test_an_error_of_python():
    crash = python_crash("hub", PYTHON)
    assert crash.reason == "IndexError: list index out of range"
    assert [(f.function, f.line) for f in crash.frames] == [("record", 12), ("<module>", 30)]
    problem = crash.problem(ROOT)
    assert (problem.line, problem.source) == (12, "hub")
    assert problem.text == "IndexError: list index out of range in record"
    assert problem.calls[0].as_text() == "record  C:\\code\\hub\\hub\\core.py(12)"


def test_the_last_of_several_errors_counts():
    """One error while another one was handled: the last one ended the program."""
    lines = [
        *PYTHON,
        "",
        "During handling of the above exception, another exception occurred:",
        "",
        "Traceback (most recent call last):",
        '  File "C:\\code\\hub\\main.py", line 31, in <module>',
        "    close()",
        "hub.errors.Closed: first line",
        "second line",
    ]
    crash = python_crash("hub", lines)
    assert crash.reason == "hub.errors.Closed: first line" and crash.details == ("second line",)
    assert [f.line for f in crash.frames] == [31]


@pytest.mark.parametrize("lines", [[], ["all good"], ["Traceback (most recent call last):"]])
def test_output_without_an_error(lines):
    assert python_crash("hub", lines) is None and managed_crash("hub", lines) is None


def test_a_syntax_error_has_a_place_without_a_function():
    lines = [
        "Traceback (most recent call last):",
        '  File "C:\\code\\hub\\main.py", line 3',
        "    def (",
        "        ^",
        "SyntaxError: invalid syntax",
    ]
    crash = python_crash("hub", lines)
    assert crash.frames == (Frame("", "C:\\code\\hub\\main.py", 3),)
    assert crash.problem(ROOT).text == "SyntaxError: invalid syntax"


@pytest.mark.parametrize(
    "head, call, line",
    [
        ("Unhandled exception. ", "at", "line"),
        ("Unhandled Exception: ", "at", "line"),
        ("Unbehandelte Ausnahme: ", "bei", "Zeile"),
        ("Exception Info: ", "at", "line"),
    ],
)
def test_an_exception_of_dotnet(head, call, line):
    lines = [
        "working",
        f"{head}System.InvalidOperationException: no device",
        " ---> System.IO.IOException: gone",
        f"   {call} Hub.Port.Open(String name) in C:\\code\\hub\\Port.cs:{line} 20",
        "   --- End of inner exception stack trace ---",
        f"   {call} Hub.Program.Main(String[] args) in C:\\code\\hub\\Program.cs:{line} 7",
        f"   {call} System.Threading.Thread.Start()",
    ]
    crash = managed_crash("hub", lines)
    assert crash.reason == "System.InvalidOperationException: no device"
    assert [(f.function, f.line) for f in crash.frames] == [
        ("Hub.Port.Open(String name)", 20),
        ("Hub.Program.Main(String[] args)", 7),
        ("System.Threading.Thread.Start()", 0),
    ]
    assert crash.details == ("---> System.IO.IOException: gone",)
    assert crash.problem(ROOT).text.endswith("no device in Hub.Port.Open")


def test_the_code_of_the_repository_goes_first():
    """A crash in a library is the fault of whoever called it."""
    frames = (
        Frame("memcpy", "D:\\a\\_work\\1\\s\\memcpy.asm", 200, "vcruntime140.dll", 16),
        Frame("Hub::copy", "c:\\Code\\hub\\src\\hub.cpp", 44, "hub.exe", 80),
        Frame("main", "c:\\Code\\hub\\src\\main.cpp", 9, "hub.exe", 30),
    )
    crash = Crash("hub", "Access violation reading 0x0", "0xC0000005", frames)
    problem = crash.problem(ROOT)
    assert (problem.line, problem.code) == (44, "0xC0000005") and "Hub::copy" in problem.text
    assert crash.first_of(Path("E:/other")).function == "memcpy", "better than nothing"
    assert Crash("hub", "x").problem(ROOT).path == ""


def test_a_frame_without_names():
    assert Frame(module="core.dll", offset=0x1F0).as_text() == "core.dll + 0x1F0"
    assert Frame("DllMain", module="core.dll").as_text() == "DllMain  core.dll"
    assert Frame().as_text() == "?"


def test_paths_of_a_test_copy_become_those_of_the_repository(tmp_path):
    copy = tmp_path / "ab12/hub"
    text = str(copy / "src/hub.cpp")
    crash = Crash(
        "hub", f"bad {text}", frames=(Frame("f", text, 3),), lines=(text,), details=(text,)
    )
    real = crash.in_real_folder(copy, ROOT)
    for seen in (real.frames[0].path, real.lines[0], real.details[0], real.reason):
        assert "ab12" not in seen and "hub.cpp" in seen
    assert crash.in_real_folder(None, ROOT) is crash


@pytest.mark.parametrize(
    "code, parameters, text",
    [
        (0xC0000005, (0, 16), "Access violation reading 0x10"),
        (0xC0000005, (1, 0), "Access violation writing 0x0"),
        (0xC0000005, (8, 5), "Access violation running 0x5"),
        (0xC0000005, (), "Access violation"),
        (0xC0000409, (7,), "The program called abort"),
        (0xC0000409, (99,), "Stopped by a safety check"),
        (0xC00000FD, (), "Stack overflow"),
        (0x12345678, (), "Exception 0x12345678"),
    ],
)
def test_codes_in_words(code, parameters, text):
    assert reason_of(code, parameters) == text


def test_which_ends_are_crashes():
    assert looks_crashed(0xC0000005) and looks_crashed(-1073741819) and looks_crashed(-11)
    assert not looks_crashed(0) and not looks_crashed(1) and not looks_crashed(259)


@pytest.mark.parametrize(
    "raw, name",
    [
        (".?AVruntime_error@std@@", "std::runtime_error"),
        (".?AUError@net@hub@@", "hub::net::Error"),
        (".H", "int"),
        (".PEBD", "const char*"),
        (".?AV?$Box@H@@", "?AV?$Box@H@@"),
        ("plain", "plain"),
    ],
)
def test_names_of_cpp_exceptions(raw, name):
    assert type_name(raw) == name


# the notes of Windows

EVENT = """<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event"><System>
<Provider Name="{provider}"/><EventID Qualifiers="0">{number}</EventID></System>
<EventData>{data}</EventData></Event>"""


def event(provider, number, *data):
    rows = "".join(f"<Data>{text}</Data>" for text in data)
    return EVENT.format(provider=provider, number=number, data=rows)


def native(pid=0x1A2C, name="hub.exe"):
    data = [name, "1.0.0.0", "66f0", "core.dll", "1.0", "66f1", "c0000005", "0000000000001f30"]
    data += [f"{pid:x}", "01db", f"C:\\code\\hub\\{name}", "C:\\code\\hub\\core.dll", "id"]
    return event("Application Error", 1000, *data)


def managed(name="hub.exe"):
    text = (
        f"Application: {name}\r\nCoreCLR Version: 10.0\r\nDescription: The process was terminated "
        "due to an unhandled exception.\r\nException Info: System.Exception: bad\r\n"
        "   at Hub.Program.Main() in C:\\code\\hub\\Program.cs:line 3\r\n"
    )
    return event(".NET Runtime", 1026, text)


PROGRAM = Path("C:/code/hub/hub.exe") if Path("C:/").anchor else Path("/code/hub/hub.exe")


def test_a_note_about_a_native_program():
    text = f"<Events>{native(3)}{native(0x1A2C, 'other.exe')}{native()}</Events>"
    crash = windowslog.read(text, PROGRAM, 0x1A2C)
    assert crash.reason == "Access violation" and crash.code == "0xC0000005"
    assert crash.frames == (Frame(module="core.dll", offset=0x1F30),)
    asked = []

    def place(module, offset):
        asked.append((module, offset))
        return Frame("Core::run", "C:\\code\\hub\\core.cpp", 8, "core.dll", offset)

    assert windowslog.read(text, PROGRAM, 0x1A2C, place).frames[0].line == 8
    assert asked == [("C:\\code\\hub\\core.dll", 0x1F30)]


def test_a_note_about_dotnet_has_the_calls():
    """Windows writes both notes, and only one of them says where."""
    text = f"<Events>{native()}{managed('other.exe')}{managed()}</Events>"
    crash = windowslog.read(text, PROGRAM, 0x1A2C)
    assert crash.reason == "System.Exception: bad" and crash.frames[0].line == 3


@pytest.mark.parametrize("text", ["", "<Events/>", "<Events>", "<Events><Event/></Events>"])
def test_no_note(text):
    assert windowslog.read(text, PROGRAM, 1) is None


def test_broken_numbers_in_a_note():
    text = f"<Events>{native().replace('c0000005', 'zz')}</Events>"
    assert windowslog.read(text, PROGRAM, 0x1A2C) is None
