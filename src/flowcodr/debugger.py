"""Watches one program for Windows until it ends, in a process of its own.

Only a debugger sees the calls that led to a crash, and damaged debug information can end the
process that reads it. So the window never does this itself. It starts this module, sends one line
with what to start, and gets lines back: what the program wrote, its crash, and its end. When the
window closes, the program goes on without a debugger.

There is no symbol server here. Only files on this computer are read."""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

FLAG = "--watch"
# how long the system waits for an event before the orders of the window are looked at
STEP = 100
MAX_FRAMES = 60
MAX_TEXT = 4096
MAX_MODULES = 2000


def command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, FLAG]
    home = str(Path(__file__).resolve().parents[1])
    code = f"import sys; sys.path.insert(0, {home!r}); from flowcodr.debugger import serve; serve()"
    return [sys.executable, "-P", "-c", code]


def place_of(module: str, offset: int):
    """The function at an address of a module, found by a process that may fail."""
    import subprocess

    from .crash import Frame

    order = json.dumps({"module": module, "offset": offset}).encode("utf-8") + b"\n"
    try:
        answer = subprocess.run(
            command(),
            input=order,
            capture_output=True,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        found = json.loads(answer.stdout)
        return Frame(**found["frame"]) if "frame" in found else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def type_name(raw: str) -> str:
    """`.?AVruntime_error@std@@` of the compiler as `std::runtime_error`."""
    if not raw.startswith("."):
        return raw
    simple = {".H": "int", ".I": "unsigned int", ".PBD": "const char*", ".PAD": "char*"}
    simple |= {".PEBD": "const char*", ".PEAD": "char*", ".N": "double", ".M": "float"}
    if raw in simple:
        return simple[raw]
    if raw[1:4] in ("?AV", "?AU") and raw.endswith("@@") and "?$" not in raw:
        return "::".join(reversed(raw[4:-2].split("@")))
    return raw[1:]


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes as w

    EXCEPTION, CREATE_THREAD, CREATE_PROCESS, EXIT_THREAD, EXIT_PROCESS = 1, 2, 3, 4, 5
    LOAD_DLL, UNLOAD_DLL, OUTPUT_TEXT = 6, 7, 8
    HANDLED, NOT_HANDLED = 0x00010002, 0x80010001
    BREAKPOINT, WX86_BREAKPOINT = 0x80000003, 0x4000001F
    CPP, CPP_MAGIC = 0xE06D7363, (0x19930520, 0x19930521, 0x19930522)
    AMD64, I386 = 0x8664, 0x014C
    U64, U32 = ctypes.c_uint64, ctypes.c_uint32
    INVALID = ctypes.c_void_p(-1).value

    class Record(ctypes.Structure):
        _fields_ = [
            ("code", U32),
            ("flags", U32),
            ("inner", ctypes.c_void_p),
            ("address", ctypes.c_void_p),
            ("count", U32),
            ("parameters", ctypes.c_size_t * 15),
        ]

    class ExceptionInfo(ctypes.Structure):
        _fields_ = [("record", Record), ("first", U32)]

    class ProcessInfo(ctypes.Structure):
        _fields_ = [
            ("file", w.HANDLE),
            ("process", w.HANDLE),
            ("thread", w.HANDLE),
            ("base", ctypes.c_void_p),
            ("debug_offset", U32),
            ("debug_size", U32),
            ("local", ctypes.c_void_p),
            ("start", ctypes.c_void_p),
            ("name", ctypes.c_void_p),
            ("unicode", w.WORD),
        ]

    class DllInfo(ctypes.Structure):
        _fields_ = [
            ("file", w.HANDLE),
            ("base", ctypes.c_void_p),
            ("debug_offset", U32),
            ("debug_size", U32),
            ("name", ctypes.c_void_p),
            ("unicode", w.WORD),
        ]

    class TextInfo(ctypes.Structure):
        _fields_ = [("text", ctypes.c_void_p), ("unicode", w.WORD), ("length", w.WORD)]

    class Details(ctypes.Union):
        _fields_ = [
            ("exception", ExceptionInfo),
            ("process", ProcessInfo),
            ("dll", DllInfo),
            ("text", TextInfo),
            ("code", U32),
            ("base", ctypes.c_void_p),
        ]

    class Event(ctypes.Structure):
        _fields_ = [("kind", U32), ("pid", U32), ("tid", U32), ("u", Details)]

    class Startup(ctypes.Structure):
        _fields_ = [
            ("size", U32),
            ("reserved", w.LPWSTR),
            ("desktop", w.LPWSTR),
            ("title", w.LPWSTR),
            *((name, U32) for name in ("x", "y", "cx", "cy", "chars", "rows", "fill", "flags")),
            ("show", w.WORD),
            ("more", w.WORD),
            ("bytes", ctypes.c_void_p),
            ("input", w.HANDLE),
            ("output", w.HANDLE),
            ("error", w.HANDLE),
        ]

    class Started(ctypes.Structure):
        _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", U32), ("tid", U32)]

    class Address(ctypes.Structure):
        _fields_ = [("offset", U64), ("segment", w.WORD), ("mode", U32)]

    class Help(ctypes.Structure):
        _fields_ = [
            ("thread", U64),
            ("stack", U32),
            ("store", U32),
            ("next", U32),
            ("frame", U32),
            ("rest", U64 * 11),
        ]

    class StackFrame(ctypes.Structure):
        _fields_ = [
            ("pc", Address),
            ("back", Address),
            ("frame", Address),
            ("stack", Address),
            ("store", Address),
            ("table", ctypes.c_void_p),
            ("parameters", U64 * 4),
            ("far", w.BOOL),
            ("virtual", w.BOOL),
            ("reserved", U64 * 3),
            ("help", Help),
            ("size", U32),
            ("inline", U32),
        ]

    class Symbol(ctypes.Structure):
        _fields_ = [
            ("size", U32),
            ("type", U32),
            ("reserved", U64 * 2),
            ("index", U32),
            ("bytes", U32),
            ("base", U64),
            ("flags", U32),
            ("value", U64),
            ("address", U64),
            ("register", U32),
            ("scope", U32),
            ("tag", U32),
            ("length", U32),
            ("limit", U32),
            ("name", ctypes.c_wchar * 1024),
        ]

    class Line(ctypes.Structure):
        _fields_ = [
            ("size", U32),
            ("key", ctypes.c_void_p),
            ("number", U32),
            ("file", w.LPWSTR),
            ("address", U64),
        ]

    class Pointers(ctypes.Structure):
        _fields_ = [("record", ctypes.c_void_p), ("context", ctypes.c_void_p)]

    class DumpInfo(ctypes.Structure):
        _pack_ = 4
        _fields_ = [("tid", U32), ("pointers", ctypes.POINTER(Pointers)), ("client", w.BOOL)]

    def _function(library, name, result, *arguments):
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments
        return function

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _help = ctypes.WinDLL("dbghelp", use_last_error=True)
    _create = _function(
        _kernel,
        "CreateProcessW",
        w.BOOL,
        w.LPCWSTR,
        w.LPWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        w.BOOL,
        U32,
        ctypes.c_void_p,
        w.LPCWSTR,
        ctypes.POINTER(Startup),
        ctypes.POINTER(Started),
    )
    _wait = _function(_kernel, "WaitForDebugEvent", w.BOOL, ctypes.POINTER(Event), U32)
    _go_on = _function(_kernel, "ContinueDebugEvent", w.BOOL, U32, U32, U32)
    _leave = _function(_kernel, "DebugActiveProcessStop", w.BOOL, U32)
    _keep = _function(_kernel, "DebugSetProcessKillOnExit", w.BOOL, w.BOOL)
    _terminate = _function(_kernel, "TerminateProcess", w.BOOL, w.HANDLE, U32)
    _close = _function(_kernel, "CloseHandle", w.BOOL, w.HANDLE)
    _open_thread = _function(_kernel, "OpenThread", w.HANDLE, U32, w.BOOL, U32)
    _read = _function(
        _kernel,
        "ReadProcessMemory",
        w.BOOL,
        w.HANDLE,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    )
    _context = _function(_kernel, "GetThreadContext", w.BOOL, w.HANDLE, ctypes.c_void_p)
    _context32 = _function(_kernel, "Wow64GetThreadContext", w.BOOL, w.HANDLE, ctypes.c_void_p)
    _is_32 = _function(_kernel, "IsWow64Process", w.BOOL, w.HANDLE, ctypes.POINTER(w.BOOL))
    _path_of = _function(_kernel, "GetFinalPathNameByHandleW", U32, w.HANDLE, w.LPWSTR, U32, U32)
    _kernel.GetCurrentProcess.restype = w.HANDLE
    _inherit = _function(_kernel, "SetHandleInformation", w.BOOL, w.HANDLE, U32, U32)
    _standard = _function(_kernel, "GetStdHandle", w.HANDLE, U32)
    _options = _function(_help, "SymSetOptions", U32, U32)
    _begin = _function(_help, "SymInitializeW", w.BOOL, w.HANDLE, w.LPCWSTR, w.BOOL)
    _end = _function(_help, "SymCleanup", w.BOOL, w.HANDLE)
    _load = _function(
        _help,
        "SymLoadModuleExW",
        U64,
        w.HANDLE,
        w.HANDLE,
        w.LPCWSTR,
        w.LPCWSTR,
        U64,
        U32,
        ctypes.c_void_p,
        U32,
    )
    _symbol = _function(
        _help, "SymFromAddrW", w.BOOL, w.HANDLE, U64, ctypes.POINTER(U64), ctypes.POINTER(Symbol)
    )
    _line = _function(
        _help,
        "SymGetLineFromAddrW64",
        w.BOOL,
        w.HANDLE,
        U64,
        ctypes.POINTER(U32),
        ctypes.POINTER(Line),
    )
    _dump = _function(
        _help,
        "MiniDumpWriteDump",
        w.BOOL,
        w.HANDLE,
        U32,
        w.HANDLE,
        U32,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    )
    _walk_types = (
        U32,
        w.HANDLE,
        w.HANDLE,
        ctypes.POINTER(StackFrame),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    )
    try:
        # functions that the optimizer put into others, which most calls of a release build are
        _walk_inline = _function(_help, "StackWalkEx", w.BOOL, *_walk_types, U32)
        _symbol_inline = _function(
            _help,
            "SymFromInlineContextW",
            w.BOOL,
            w.HANDLE,
            U64,
            U32,
            ctypes.POINTER(U64),
            ctypes.POINTER(Symbol),
        )
        _line_inline = _function(
            _help,
            "SymGetLineFromInlineContextW",
            w.BOOL,
            w.HANDLE,
            U64,
            U32,
            U64,
            ctypes.POINTER(U32),
            ctypes.POINTER(Line),
        )
    except AttributeError:
        _walk_inline = None
    _walk = _function(_help, "StackWalk64", w.BOOL, *_walk_types)
    _table = ctypes.cast(_help.SymFunctionTableAccess64, ctypes.c_void_p)
    _base = ctypes.cast(_help.SymGetModuleBase64, ctypes.c_void_p)
    # names without decoration, only when they are needed, with lines, and without questions
    SYMBOLS = 0x2 | 0x4 | 0x10 | 0x200 | 0x80000

    def _block(env: dict[str, str]) -> ctypes.Array:
        rows = sorted(env.items(), key=lambda row: row[0].upper())
        return ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in rows) + "\0")

    class Watch:
        """One program from its start to its end."""

        def __init__(self, order: dict, tell, stop: threading.Event, leave: threading.Event):
            self.order, self.tell = order, tell
            self.stop, self.leave = stop, leave
            self.process = self.pid = None
            self.modules: dict[int, tuple[str, int]] = {}
            self.threads: dict[int, int] = {}
            self.begun: set[int] = set()
            self.small = False
            self.ended = False
            self.crashed = False

        def start(self) -> int:
            """The error of the system, or 0."""
            import subprocess

            startup, started = Startup(), Started()
            startup.size = ctypes.sizeof(startup)
            # 1: only this program, and not the ones that it starts
            flags = 0x2 | 0x400
            if self.order.get("console"):
                flags |= 0x10
            else:
                startup.flags = 0x100
                startup.output = startup.error = _standard(-12 & 0xFFFFFFFF)
            env = {k: v for k, v in self.order["env"].items() if not k.startswith("=")}
            # the heap for debugging is slow and hides errors
            env["_NO_DEBUG_HEAP"] = "1"
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(self.order["command"]))
            made = _create(
                None,
                line,
                None,
                None,
                not self.order.get("console"),
                flags,
                _block(env),
                self.order["folder"],
                ctypes.byref(startup),
                ctypes.byref(started),
            )
            if not made:
                return ctypes.get_last_error() or 1
            self.pid, self.process = started.pid, started.process
            _close(started.thread)
            _keep(False)
            answer = w.BOOL()
            _is_32(self.process, ctypes.byref(answer))
            self.small = bool(answer.value)
            return 0

        def run(self):
            event = Event()
            while not self.ended:
                if self.stop.is_set():
                    self.stop.clear()
                    _terminate(self.process, 1)
                if self.leave.is_set():
                    _leave(self.pid)
                    return
                if not _wait(ctypes.byref(event), STEP):
                    continue
                answer = HANDLED
                try:
                    answer = self._handle(event)
                except OSError as exc:
                    self.tell({"note": str(exc)})
                finally:
                    _go_on(event.pid, event.tid, answer)
            if self.process:
                _close(self.process)

        def _handle(self, event: Event) -> int:
            kind = event.kind
            if kind == EXCEPTION:
                return self._exception(event)
            if kind == CREATE_PROCESS:
                info = event.u.process
                self.threads[event.tid] = info.thread
                self._loaded(info.base, info.file)
            elif kind == LOAD_DLL:
                self._loaded(event.u.dll.base, event.u.dll.file)
            elif kind == UNLOAD_DLL:
                self.modules.pop(event.u.base or 0, None)
            elif kind == CREATE_THREAD:
                # the first field of this event is the handle of the thread
                self.threads[event.tid] = event.u.process.file
            elif kind == EXIT_THREAD:
                self.threads.pop(event.tid, None)
            elif kind == OUTPUT_TEXT:
                self._said(event.u.text)
            elif kind == EXIT_PROCESS:
                self.ended = True
                self.tell({"ended": event.u.code})
            return HANDLED

        def _loaded(self, base, file):
            path = ""
            if file:
                name = ctypes.create_unicode_buffer(32768)
                if _path_of(file, name, len(name), 0):
                    path = name.value.removeprefix("\\\\?\\")
                _close(file)
            if base and len(self.modules) < MAX_MODULES:
                self.modules[base] = path, self._size(base)

        def _bytes(self, address: int, count: int) -> bytes:
            data, done = ctypes.create_string_buffer(count), ctypes.c_size_t()
            _read(self.process, address, data, count, ctypes.byref(done))
            return data.raw[: done.value]

        def _number(self, address: int, count: int = 4) -> int:
            return int.from_bytes(self._bytes(address, count), "little")

        def _text(self, address: int, wide: bool = False, limit: int = 1024) -> str:
            """A string in the memory of the program, page by page because its end is unknown."""
            data, size = b"", 2 if wide else 1
            while address and len(data) < limit:
                part = self._bytes(address + len(data), min(64, limit - len(data)))
                data += part
                end = next(
                    (
                        i
                        for i in range(0, len(data) - size + 1, size)
                        if not any(data[i : i + size])
                    ),
                    -1,
                )
                if end >= 0:
                    data = data[:end]
                    break
                if len(part) < 64:
                    break
            return data.decode("utf-16-le" if wide else "mbcs", "replace")

        def _size(self, base: int) -> int:
            return self._number(base + self._number(base + 0x3C) + 0x50)

        def _said(self, info: TextInfo):
            text = self._text(info.text, bool(info.unicode), MAX_TEXT)
            for line in text.splitlines():
                if line.strip():
                    self.tell({"line": line})

        # crashes

        def _exception(self, event: Event) -> int:
            record = event.u.exception.record
            code = record.code
            if code in (BREAKPOINT, WX86_BREAKPOINT) and code not in self.begun:
                # the system stops every program once when it is ready to run
                self.begun.add(code)
                return HANDLED
            if event.u.exception.first or self.crashed:
                return NOT_HANDLED
            self.crashed = True
            parameters = [record.parameters[i] for i in range(min(record.count, 15))]
            found = {
                "code": code,
                "parameters": parameters,
                "frames": [],
                "details": [],
                "dump": "",
            }
            try:
                if code == CPP:
                    found["details"] = self._thrown(parameters)
                found["frames"] = self._stack(event.tid)
                found["dump"] = self._write_dump(event)
            finally:
                self.tell({"crash": found})
            return NOT_HANDLED

        def _thrown(self, parameters: list[int]) -> list[str]:
            """The type of a C++ exception, and its text if it is one of the standard library."""
            if len(parameters) < 3 or parameters[0] not in CPP_MAGIC:
                return []
            thing, info = parameters[1], parameters[2]
            base = parameters[3] if len(parameters) > 3 else 0
            wide = not self.small
            kinds = base + self._number(info + 12)
            names, text = [], ""
            for index in range(min(self._number(kinds), 16)):
                kind = base + self._number(kinds + 4 + index * 4)
                described = base + self._number(kind + 4)
                raw = self._text(described + (16 if wide else 8))
                names.append(type_name(raw))
                if raw == ".?AVexception@std@@" and not text:
                    size = 8 if wide else 4
                    place = thing + self._number(kind + 8) + size
                    text = self._text(self._number(place, size))
            first = names[0] if names else ""
            return [f"{first}: {text}" if text else first] if first else []

        def _stack(self, tid: int) -> list[dict]:
            thread = self.threads.get(tid) or _open_thread(0x1FFFFF, False, tid)
            if not thread:
                return []
            _options(SYMBOLS)
            # an own search path, so that nobody asks a server
            places = {str(Path(path).parent) for path, _ in self.modules.values() if path}
            own = str(Path(self.order["command"][0]).parent)
            if not _begin(self.process, ";".join([own, *sorted(places)[:40]]), False):
                return []
            try:
                for base, (path, size) in self.modules.items():
                    _load(self.process, None, path or None, None, base, size, None, 0)
                return self._walked(thread)
            finally:
                _end(self.process)

        def _walked(self, thread) -> list[dict]:
            raw = ctypes.create_string_buffer(2048 + 16)
            # the processor wants this one at a multiple of 16
            place = (ctypes.addressof(raw) + 15) & ~15
            frame = StackFrame()
            if self.small:
                ctypes.c_uint32.from_address(place).value = 0x1003F
                if not _context32(thread, place):
                    return []
                offsets, size, machine = (0xB8, 0xB4, 0xC4), 4, I386
            else:
                ctypes.c_uint32.from_address(place + 0x30).value = 0x10000B
                if not _context(thread, place):
                    return []
                offsets, size, machine = (0xF8, 0xA0, 0x98), 8, AMD64
            kind = ctypes.c_uint32 if size == 4 else ctypes.c_uint64
            parts = (frame.pc, frame.frame, frame.stack)
            for part, offset in zip(parts, offsets, strict=True):
                part.offset, part.mode = kind.from_address(place + offset).value, 3
            frame.size = ctypes.sizeof(frame)
            found, seen = [], set()
            while len(found) < MAX_FRAMES:
                arguments = (machine, self.process, thread, ctypes.byref(frame), place)
                arguments += (None, _table, _base, None)
                if _walk_inline is not None:
                    good = _walk_inline(*arguments, 0)
                else:
                    good = _walk(*arguments)
                here = frame.pc.offset, frame.stack.offset, frame.inline
                if not good or not frame.pc.offset or here in seen:
                    break
                seen.add(here)
                found.append(self._frame(frame, not found))
            return found

        def _frame(self, frame: StackFrame, first: bool) -> dict:
            # a return address belongs to the line after the call
            address = frame.pc.offset if first else frame.pc.offset - 1
            symbol, line = Symbol(), Line()
            symbol.size, symbol.limit = 88, 1023
            line.size = ctypes.sizeof(line)
            away, column = U64(), U32()
            inline = _walk_inline is not None and (frame.inline >> 8) & 0xFF == 2
            if inline:
                arguments = (self.process, address, frame.inline)
                named = _symbol_inline(*arguments, ctypes.byref(away), ctypes.byref(symbol))
                placed = _line_inline(*arguments, 0, ctypes.byref(column), ctypes.byref(line))
            else:
                named = _symbol(self.process, address, ctypes.byref(away), ctypes.byref(symbol))
                placed = _line(self.process, address, ctypes.byref(column), ctypes.byref(line))
            module, base = self._module(address)
            return {
                "function": symbol.name if named else "",
                "path": line.file if placed and line.file else "",
                "line": line.number if placed else 0,
                "module": Path(module).name,
                "offset": address - base,
            }

        def _module(self, address: int) -> tuple[str, int]:
            for base, (path, size) in self.modules.items():
                if base <= address < base + size:
                    return path, base
            return "", 0

        def _write_dump(self, event: Event) -> str:
            place = self.order.get("dump")
            thread = self.threads.get(event.tid)
            if not place or not thread:
                return ""
            import msvcrt

            raw = ctypes.create_string_buffer(2048 + 16)
            context = (ctypes.addressof(raw) + 15) & ~15
            ctypes.c_uint32.from_address(context + 0x30).value = 0x10001F
            if not _context(thread, context):
                return ""
            record = event.u.exception.record
            pointers = Pointers(ctypes.addressof(record), context)
            info = DumpInfo(event.tid, ctypes.pointer(pointers), False)
            Path(place).parent.mkdir(parents=True, exist_ok=True)
            with open(place, "wb") as file:
                handle = msvcrt.get_osfhandle(file.fileno())
                # with the threads, unloaded modules and what the variables point to
                good = _dump(self.process, self.pid, handle, 0x1060, ctypes.byref(info), None, None)
            if not good:
                Path(place).unlink(missing_ok=True)
            return place if good else ""


def _place(order: dict) -> dict:
    """The function and the line for an address in a file, without a program that runs."""
    path = order["module"]
    watch = Watch({"command": [path]}, None, None, None)
    watch.process, base = _kernel.GetCurrentProcess(), 0x10000000
    _options(SYMBOLS)
    if not _begin(watch.process, str(Path(path).parent), False):
        return {}
    watch.modules[base] = path, 0x7FFFFFFF
    _load(watch.process, None, path, None, base, 0, None, 0)
    frame = StackFrame()
    frame.pc.offset = base + order["offset"]
    return {"frame": watch._frame(frame, True)}


def serve():
    """Start what the first line of the input says, and watch it."""
    stream = os.fdopen(os.dup(0), "r", encoding="utf-8")
    target = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    lock = threading.Lock()

    def tell(message: dict):
        with lock:
            try:
                target.write(json.dumps(message) + "\n")
                target.flush()
            except (OSError, ValueError):
                leave.set()

    stop, leave = threading.Event(), threading.Event()
    # the program must not get hold of the pipes of this process
    for descriptor in (0, 1):
        with open(os.devnull, "r+") as nothing:
            os.dup2(nothing.fileno(), descriptor, inheritable=False)
    order = json.loads(stream.readline())
    if sys.platform != "win32":
        tell({"failed": 0, "text": "Only for Windows"})
        return

    if "module" in order:
        tell(_place(order))
        return

    def listen():
        for line in stream:
            if line.strip() == "stop":
                stop.set()
        # the window is gone
        leave.set()

    watch = Watch(order, tell, stop, leave)
    _inherit(_standard(-12 & 0xFFFFFFFF), 1, 1)
    problem = watch.start()
    if problem:
        tell({"failed": problem, "text": ctypes.FormatError(problem).strip()})
        return
    tell({"started": watch.pid})
    threading.Thread(target=listen, daemon=True).start()
    watch.run()
