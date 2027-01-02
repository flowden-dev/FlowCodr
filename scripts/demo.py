"""Render the documentation screenshots of the real UI against disposable sample repositories.

Usage: python scripts/demo.py [output-folder]   (default: docs/images)
"""

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

# popups need a screen that is larger than the default one. The path has to be relative,
# because Qt splits this value at colons
os.environ.setdefault(
    "QT_QPA_PLATFORM",
    f"offscreen:configfile={os.path.relpath(Path(__file__).with_name('demo-screen.json'))}",
)
os.environ.setdefault("QT_SCALE_FACTOR", "2")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from cpp_project import fill, install_studio, project_text, solution_text
from picture_samples import badge, saved
from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QTextCursor
from PySide6.QtWidgets import QApplication

from flowcodr import guard, keyboard
from flowcodr.app import configure
from flowcodr.buildmodel import Setup
from flowcodr.buildpage import PAGE_INVESTIGATOR, PAGE_OUTPUT, PAGE_PROJECT, PAGE_SETUP
from flowcodr.components import ROLE_LABEL, mono
from flowcodr.crash import Crash, Frame
from flowcodr.dialogs import LeakDialog, PatchAllDialog, SettingsDialog
from flowcodr.news import COMMITS, News
from flowcodr.runs import report_of
from flowcodr.storage import HistoryEntry, Store, path_key
from flowcodr.theme import C
from flowcodr.toast import Toast
from flowcodr.vcxproj import SETTINGS
from flowcodr.window import TAB_NOTES, MainWindow
from flowcodr.words import WordGroup

SERVER = """[server]
host = stats.internal
port = 3306
user = hud
"""
FILES = {
    "src/ring_buffer.hpp": """#pragma once

#include <array>
#include <cstddef>
#include <optional>

template <typename T, std::size_t Capacity>
class RingBuffer {
public:
    // Adds a value. Returns false when the buffer is full.
    bool push(const T& value) {
        if (count == Capacity)
            return false;
        items[head] = value;
        head = (head + 1) % Capacity;
        ++count;
        return true;
    }

    std::optional<T> pop() {
        if (count == 0)
            return std::nullopt;
        T value = items[tail];
        tail = (tail + 1) % Capacity;
        --count;
        return value;
    }

    std::size_t size() const { return count; }

private:
    std::array<T, Capacity> items{};
    std::size_t head = 0;
    std::size_t tail = 0;
    std::size_t count = 0;
};
""",
    "src/sensor_hub.hpp": """#pragma once

#include <atomic>
#include <cstdint>
#include <vector>

namespace hub {

enum class Channel { Temperature, Pressure, Humidity };

// what happened to a recorded sample
enum class Outcome : std::uint8_t {
    Stored,   // waits for the next drain
    Dropped,  // the buffer was full
};

struct Sample {
    double time;
    Channel channel;
    double value;
};

class SensorHub {
public:
    Outcome record(const Sample& sample);
    std::vector<Sample> drain();
    double average(Channel channel) const;

private:
    std::vector<Sample> history;
    std::atomic<int> dropped{0};
};

}  // namespace hub
""",
    "src/sensor_hub.cpp": """#include "ring_buffer.hpp"
#include "sensor_hub.hpp"

#include <chrono>

namespace hub {

static RingBuffer<Sample, 256> pending;

Outcome SensorHub::record(const Sample& sample) {
    if (!pending.push(sample)) {
        ++dropped;
        return Outcome::Dropped;
    }
    return Outcome::Stored;
}

std::vector<Sample> SensorHub::drain() {
    std::vector<Sample> out;
    while (auto sample = pending.pop())
        out.push_back(*sample);
    return out;
}

double SensorHub::average(Channel channel) const {
    double sum = 0.0;
    int seen = 0;
    for (const auto& sample : history) {
        if (sample.channel != channel)
            continue;
        sum += sample.value;
        ++seen;
    }
    return sum / seen;
}

}  // namespace hub
""",
    "tools/export_csv.py": '''"""Export drained sensor samples for spreadsheets."""

import json
import sys
from pathlib import Path


def export(source: Path, target: Path) -> int:
    samples = json.loads(source.read_text())
    lines = []
    for sample in samples:
        lines.append(f"{sample['time']},{sample['channel']},{sample['value']}")
    target.write_text("\\n".join(lines))
    return len(lines)


if __name__ == "__main__":
    count = export(Path(sys.argv[1]), Path(sys.argv[2]))
    print(f"exported {count} samples")
''',
    "README.md": """# Sensor hub

Collects samples from several sensors and hands them to the UI in batches.

## Use

1. Create a `SensorHub`.
2. Call `record` for every sample.
3. Call `drain` once per frame.

> `record` and `drain` must run on the same thread.

| Setting | Default | Meaning |
| --- | ---: | --- |
| Capacity | 256 | Samples kept before new ones are dropped |

## Build

```sh
cmake -S . -B build
cmake --build build
```
""",
    "CMakeLists.txt": """cmake_minimum_required(VERSION 3.24)
project(sensor_hub LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)

add_library(sensor_hub src/sensor_hub.cpp)
target_include_directories(sensor_hub PUBLIC src)
""",
}

CHANGED = {
    "src/ring_buffer.hpp": FILES["src/ring_buffer.hpp"]
    .replace("#include <cstddef>\n", "#include <cstddef>\n#include <mutex>\n")
    .replace(
        "    bool push(const T& value) {\n        if (count == Capacity)",
        "    bool push(const T& value) {\n        std::scoped_lock lock(guard);\n        if (count == Capacity)",
    )
    .replace(
        "    std::optional<T> pop() {\n        if (count == 0)",
        "    std::optional<T> pop() {\n        std::scoped_lock lock(guard);\n        if (count == 0)",
    )
    .replace(
        "    std::size_t size() const { return count; }",
        "    std::size_t size() const {\n        std::scoped_lock lock(guard);\n        return count;\n    }",
    )
    .replace(
        "    std::size_t count = 0;\n",
        "    std::size_t count = 0;\n    // shared by the sensor thread and the UI\n"
        "    mutable std::mutex guard;\n",
    ),
    "src/sensor_hub.hpp": FILES["src/sensor_hub.hpp"].replace(
        "    Dropped,  // the buffer was full\n",
        "    Ignored,  // the value is not a number\n    Dropped,  // the buffer was full\n",
    ),
    "src/sensor_hub.cpp": FILES["src/sensor_hub.cpp"]
    .replace("#include <chrono>\n", "#include <chrono>\n#include <cmath>\n")
    .replace(
        "    if (!pending.push(sample)) {\n        ++dropped;",
        "    if (std::isnan(sample.value))\n        return Outcome::Ignored;\n"
        "    history.push_back(sample);\n    if (!pending.push(sample)) {\n"
        "        dropped.fetch_add(1, std::memory_order_relaxed);",
    )
    .replace(
        "    return sum / seen;",
        "    return seen ? sum / seen : 0.0;",
    ),
    "tools/export_csv.py": '''"""Export drained sensor samples for spreadsheets."""

import csv
import json
import sys
from pathlib import Path

FIELDS = ("time", "channel", "value")


def export(source: Path, target: Path) -> int:
    samples = json.loads(source.read_text(encoding="utf-8"))
    with target.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()  # spreadsheets need the column names
        writer.writerows(samples)
    return len(samples)


if __name__ == "__main__":
    count = export(Path(sys.argv[1]), Path(sys.argv[2]))
    print(f"exported {count} samples")
''',
    "CMakeLists.txt": FILES["CMakeLists.txt"]
    + """
enable_testing()
add_executable(ring_buffer_tests tests/ring_buffer_tests.cpp)
target_link_libraries(ring_buffer_tests PRIVATE sensor_hub)
add_test(NAME ring_buffer COMMAND ring_buffer_tests)
""",
    "README.md": FILES["README.md"]
    .replace("in batches.", "in batches. Recording is **thread safe**.")
    .replace(
        "> `record` and `drain` must run on the same thread.",
        "> `record` may run on a sensor thread while the UI calls `drain`.",
    )
    .replace(
        "are dropped |\n",
        "are dropped |\n| Dropped | 0 | Counts samples that did not fit |\n",
    )
    .replace("cmake --build build\n", "cmake --build build\nctest --test-dir build\n"),
    "tests/ring_buffer_tests.cpp": """#include "ring_buffer.hpp"

#include <cassert>

int main() {
    RingBuffer<int, 2> buffer;
    assert(buffer.push(1));
    assert(buffer.push(2));
    assert(!buffer.push(3));
    assert(buffer.pop() == 1);
    assert(buffer.push(3));
    assert(buffer.pop() == 2);
    assert(buffer.pop() == 3);
    assert(!buffer.pop());
}
""",
}

PACKER = {
    "packer/pack.py": '''"""Pack loose assets into one archive."""

import zipfile
from pathlib import Path


def pack(folder: Path, target: Path) -> int:
    count = 0
    with zipfile.ZipFile(target, "w") as archive:
        for path in folder.rglob("*"):
            archive.write(path, path.relative_to(folder))
            count += 1
    return count
''',
}

PACKER_CHANGED = {
    "packer/pack.py": '''"""Pack loose assets into one archive."""

import zipfile
from pathlib import Path

SKIP = {".DS_Store", "Thumbs.db"}


def pack(folder: Path, target: Path) -> int:
    count = 0
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob("*")):
            if path.is_dir() or path.name in SKIP:
                continue
            archive.write(path, path.relative_to(folder).as_posix())
            count += 1
    return count
''',
}

# a Visual Studio solution for the pictures of the builds
VIEWER = {
    "frame-viewer.sln": solution_text(("viewer", "render")),
    "viewer/viewer.vcxproj": project_text("viewer", ["main.cpp", "Window.cpp"]),
    "render/render.vcxproj": project_text("render", ["Renderer.cpp", "FrameClock.cpp"]),
    "viewer/main.cpp": """#include "Window.hpp"

int main() {
    Window window(1280, 720);
    return window.run();
}
""",
    "viewer/Window.hpp": """#pragma once

class Window {
public:
    Window(int width, int height);
    int run();
};
""",
    "viewer/Window.cpp": '#include "Window.hpp"\n\nint Window::run() { return 0; }\n',
    "render/FrameClock.hpp": """#pragma once

#include <chrono>

class FrameClock {
public:
    using Time = std::chrono::steady_clock::time_point;

    // sleeps until the next frame is due
    void waitFor(double framesPerSecond);
    double seconds() const;

private:
    Time last{};
};
""",
    "render/FrameClock.cpp": """#include "FrameClock.hpp"

#include <thread>

// TAKE_TIME(4)
void FrameClock::waitFor(double framesPerSecond) {
    const std::chrono::duration<double> frame(1.0 / framesPerSecond);
    std::this_thread::sleep_until(last + frame);
    last = std::chrono::steady_clock::now();
}

double FrameClock::seconds() const {
    return std::chrono::duration<double>(last.time_since_epoch()).count();
}
""",
    "render/Renderer.hpp": """#pragma once

#include "FrameClock.hpp"

class Renderer {
public:
    void draw();
    int frames() const { return drawn; }

private:
    FrameClock clock;
    int drawn = 0;
};
""",
    "render/Renderer.cpp": """#include "Renderer.hpp"

#include <cmath>

static void clear();
static void present();

void Renderer::draw() {
    clear();
    ++drawn;
    present();
}
""",
}
VIEWER_CHANGED = {
    "render/Renderer.cpp": VIEWER["render/Renderer.cpp"].replace(
        "    ++drawn;\n    present();\n",
        "    ++drawn;\n"
        "    // the display shows no more than this\n"
        "    clock.wait(kTargetFps);\n"
        "    present();\n",
    ),
}
VIEWER_FIXED = {
    "render/Renderer.cpp": VIEWER_CHANGED["render/Renderer.cpp"]
    .replace("static void clear();", "constexpr double kTargetFps = 60.0;\n\nstatic void clear();")
    .replace("clock.wait(", "clock.waitFor("),
}
MISTAKES = {
    "Renderer.cpp": [
        ["clock.wait(", "error C2039", "'wait': is not a member of 'FrameClock'"],
        ["wait(kTargetFps", "error C2065", "'kTargetFps': undeclared identifier"],
    ]
}

REPORT = {
    "schema": 1,
    "title": "Thread-safe ring buffer and cleaner asset packs",
    "status": {"state": "done"},
    "repositories": [
        {"name": "sensor-hub", "patch": "01-sensor-hub.patch"},
        {"name": "asset-packer", "patch": "02-asset-packer.patch"},
    ],
    "attention": [
        {
            "level": "required",
            "text": "Re-run CMake so the new `ring_buffer_tests` target appears.",
            "command": "cmake -S . -B build",
        },
        {
            "level": "recommended",
            "text": "Run the tests after building.",
            "command": "ctest --test-dir build -C Debug",
        },
    ],
    "summary": [
        {
            "label": "sensor-hub",
            "text": "`RingBuffer` locks a mutex in `push`, `pop` and `size`, so the hub can record from a sensor thread.",
        },
        {
            "label": "sensor-hub",
            "text": "`SensorHub::average` returns 0 for a channel without samples instead of dividing by zero.",
        },
        {
            "label": "asset-packer",
            "text": "Packs are compressed and sorted, and skip folders and system files.",
        },
    ],
    "problems": [],
    "checks": [
        {"name": "Patches apply cleanly", "result": "passed"},
        {"name": "Unit tests (4)", "result": "passed"},
        {"name": "Windows build", "result": "skipped", "note": "No MSVC in the build sandbox."},
    ],
    "commits": [
        {
            "patch": "01-sensor-hub.patch",
            "message": "Make the ring buffer thread safe\n\nThe hub records samples from the sensor thread while the UI drains them, so push, pop and size now share one mutex. average() no longer divides by zero for an empty channel, and the exporter writes real CSV with a header.",
        },
        {
            "patch": "02-asset-packer.patch",
            "message": "Compress packs and skip system files\n\nPacks were stored uncompressed, in file system order and with folder entries and Thumbs.db files inside. They are now deflated, sorted and limited to real assets.",
        },
    ],
}

ONE_CLICK = (
    "confirm_when_reviewed",
    "commit_after_apply",
    "push_after_commit",
    "close_after_apply",
)
# (days ago, patch, repository, title, commit, subject, pushed, undone)
EARLIER = (
    (0.1, "game-tools", "Faster texture import", "4c19e02", "Import textures in parallel", 1, 0),
    (1, "shader-lab", "Preview on two screens", "b7730fd", "Remember the preview window", 1, 0),
    (1.2, "shader-lab", "Preview on two screens", "", "", 0, 1),
    (3, "notes-cli", "Search in archived notes", "91ae6c4", "Search archived notes too", 0, 0),
    (9, "dotfiles", "Shorter prompt", "0de85b1", "Shorten the prompt", 1, 0),
    (16, "build-scripts", "Reuse the compiler cache", "e2f4a90", "Keep the cache in CI", 1, 0),
)
OTHER_REPOS = ("game-tools", "notes-cli", "shader-lab", "dotfiles", "build-scripts")


# the commits for the picture of the Investigator
LOGGER = (
    "Ask for the port only once",
    "Close the port after an error",
    "Keep the last value after a reset",
    "Save the window size",
    "Show the age of a value",
    "Add a filter for spikes",
    "Draw the chart without flicker",
    "Scale the values of each channel",
    "Move the parser into its own file",
    "Reset the counter at midnight",
    "Write the log in the background",
    "Read the limits from a file",
)
LOGGER_CHECK = """import sys

if {broken}:
    print("logger.py(1): error: test_scale: 40.0 is not 0.4")
    sys.exit(1)
"""


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True).stdout


def make_repo(folder: Path, name: str, files: dict) -> Path:
    repo = folder / name
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "--initial-branch=main")
    for key, value in (
        ("commit.gpgSign", "false"),
        ("core.autocrlf", "false"),
        ("user.name", "Demo"),
        ("user.email", "demo@example.invalid"),
        ("core.hooksPath", str(folder.parent / "empty-hooks")),
    ):
        git(repo, "config", key, value)
    for path, text in files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "sample")
    return repo


def changed_patch(repo: Path, changes: dict) -> bytes:
    for path, text in changes.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
    git(repo, "add", "-N", ".")
    data = git(repo, "diff", "--binary")
    git(repo, "reset", "-q")
    git(repo, "checkout", "-q", "--", ".")
    git(repo, "clean", "-fdq")
    return data


def build(folder: Path):
    (folder / "empty-hooks").mkdir()
    hub = make_repo(folder / "dev", "sensor-hub", FILES)
    git(hub, "checkout", "-q", "-b", "feature/thread-safe-buffer")
    packer = make_repo(folder / "dev", "asset-packer", PACKER)
    bundle = folder / "downloads" / "thread-safe-buffer.zip"
    bundle.parent.mkdir(parents=True)
    data = json.dumps(REPORT).replace("<", "\\u003c")
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr(
            "__README.html",
            f'<!doctype html><script type="application/json" id="report-data">{data}</script>',
        )
        archive.writestr("01-sensor-hub.patch", changed_patch(hub, CHANGED))
        archive.writestr("02-asset-packer.patch", changed_patch(packer, PACKER_CHANGED))
    others = [make_repo(folder / "dev", n, {"README.md": f"# {n}\n"}) for n in OTHER_REPOS]
    viewer = make_repo(folder / "dev", "frame-viewer", VIEWER)
    broken = folder / "downloads" / "frame-viewer.patch"
    broken.write_bytes(changed_patch(viewer, VIEWER_CHANGED))
    return hub, packer, viewer, bundle, broken, others


class Patcher:
    """Replaces something for good, because the script ends afterwards."""

    @staticmethod
    def setattr(target, name, value):
        setattr(target, name, value)


class Stage:
    """A window with sample repositories, and the pictures taken of it."""

    def __init__(self, app, output: Path, folder: Path):
        self.app, self.output, self.folder = app, output, folder
        self.shots: list[Path] = []
        (self.hub, self.packer, self.viewer, self.bundle, self.broken, others) = build(folder)
        self.store = Store(folder / "settings")
        for repo in (*others[:3], self.packer, self.hub, self.viewer, *others[3:]):
            self.store.remember(repo)
        self.store.set("font_size", 11)
        self.window = MainWindow(self.store, [])
        self.window.resize(1440, 860)
        self.window.show()

    def wait(self, ready, seconds: float = 40):
        deadline = time.monotonic() + seconds
        while not ready():
            if time.monotonic() > deadline:
                raise TimeoutError("The window did not get ready for a picture.")
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()

    def idle(self):
        view = self.window.build_view
        self.wait(lambda: self.window.engine and self.window.idle() and not view._jobs)

    def open(self, path: Path, count: int):
        self.window.open_path(str(path))
        tabs = self.window.tabs
        self.wait(lambda: len(tabs()) == count and self.window.idle())
        self.wait(lambda: all(t.review and t.diff.rendered.left for t in tabs()))
        return tabs()

    def show_file(self, tab, name: str):
        files = tab.patch.files
        tab._select_file(next(i for i, c in enumerate(files) if c.path.endswith(name)))
        self.wait(lambda: self.window.idle() and tab.diff.rendered.left)
        self.app.processEvents()

    def _label_paths(self):
        """Folders look as on Windows."""
        for tab in self.window.tabs():
            tab.splitter.setSizes([300, 1140])
            for i in range(tab.repos.count()):
                path = Path(tab.repos.itemData(i))
                tab.repos.setItemData(i, f"C:\\dev\\{path.name}", ROLE_LABEL)
            tab.repos.update()
        output = self.window.build_view.output
        text = output.toPlainText()
        if str(self.folder) in text:
            lines = [
                line.replace(f"{self.folder}/dev", "C:/dev").replace("/", "\\")
                if str(self.folder) in line
                else line
                for line in text.split("\n")
            ]
            output.show_lines(lines)

    def save(self, name: str, widget=None, popup=None):
        self._label_paths()
        self.app.processEvents()
        image = (widget or self.window).grab()
        if popup is not None:
            # a window of its own, on top of the other one
            painter = QPainter(image)
            painter.drawPixmap(popup.pos() - self.window.pos(), popup.grab())
            painter.end()
        self._write(name, image)

    def _write(self, name: str, image):
        target = self.output / name
        image.save(str(target))
        self.shots.append(target)

    def spot(self, tab, needle: str, name: str):
        """Row and column of a name in the new version."""
        for row, line in enumerate(tab.diff.right.lines):
            if needle in line.text:
                return row, line.text.index(needle) + needle.index(name)
        raise ValueError(needle)

    # pictures

    def review(self):
        window = self.window
        hub, _ = self.open(self.bundle, 2)
        window.select_tab(hub)
        self.show_file(hub, "ring_buffer.hpp")
        hub.diff.navigate(1)
        self.save("review.png")
        hub.set_page(TAB_NOTES)
        self.save("notes.png")
        hub.set_page(0)
        self.show_file(hub, "README.md")
        hub.diff.navigate(1)
        self.save("markdown.png")
        self.show_file(hub, "hub.cpp")
        hub.diff.navigate(1)
        window.activateWindow()
        row, column = self.spot(hub, "Outcome::Dropped", "Dropped")
        hover = hub.tools.hover
        hover.moved(hub.diff.right, row, column + 1, lambda *at: hub.tools._place(True, *at))
        self.wait(lambda: hover.card and hover.card.isVisible() and hover.card.uses.text())
        self.save("hover.png", popup=hover.card)
        hover.hide()
        hub.tools.look_up("references", True, *self.spot(hub, "pending.push", "push"))
        pages = hub.tools.inspectors
        self.wait(lambda: pages.current() and pages.current().found)
        self.wait(lambda: pages.current().pages.currentIndex() == 0)
        self.save("references.png")
        hub.tools.show_compare()
        row, _ = self.spot(hub, "dropped.fetch_add", "dropped")
        hub.tools.write_remark(True, row)
        box = hub.tools._remark_popup
        box.editor.setPlainText("Why relaxed? The UI reads this value too.")
        self.save("comments.png", popup=box)
        box.close()
        tools = hub.tools
        for text in ("std::isnan(sample.value)", "seen ? sum / seen : 0.0"):
            found = [i for i, line in enumerate(hub.diff.right.lines) if text in line.text]
            for row in found[:1]:
                column = hub.diff.right.lines[row].text.index(text)
                cursor = QTextCursor(hub.diff.right.document().findBlockByNumber(row))
                cursor.movePosition(QTextCursor.MoveOperation.Right, n=column)
                cursor.movePosition(
                    QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor, len(text)
                )
                hub.diff.right.setTextCursor(cursor)
                tools.write_remark(True, row)
                tools._remark_popup.editor.setPlainText("Can this be simpler?")
                tools._remark_popup.close()
        tools.show_remarks(hub.remarks_button)
        self.save("annotations.png", popup=tools._list_popup)
        tools._list_popup.close()
        for key in ONE_CLICK:
            window.set_option(key, True)
        for i in range(len(hub.patch.files)):
            hub._set_reviewed(i, True)
        self.steps(hub)
        for key in ONE_CLICK:
            window.set_option(key, False)
        for tab in window.tabs():
            window.close_tab(tab)

    def steps(self, tab):
        """The window with a number on each control of the usual workflow."""
        self._label_paths()
        self.app.processEvents()
        image = self.window.grab()
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(mono(12, True))
        anchors = (
            tab.next_change.mapTo(self.window, tab.next_change.rect().topRight()),
            tab.ack.mapTo(self.window, QPoint(4, -8)),
            tab.apply_button.mapTo(self.window, tab.apply_button.rect().topRight()),
        )
        for number, center in enumerate(anchors, 1):
            badge = QRectF(center.x() - 13, center.y() - 13, 26, 26)
            painter.setPen(QColor(C.VOID))
            painter.setBrush(QColor(C.AMBER))
            painter.drawEllipse(badge)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(number))
        painter.end()
        self._write("steps.png", image)

    def builds(self):
        window, view = self.window, self.window.build_view
        release = ("Release|x64",)
        setup = Setup("frame-viewer.sln", release, test_modes=release, later_modes=release)
        window.builds.save_setup(self.viewer, setup)
        (tab,) = self.open(self.broken, 1)
        tab.ack.setChecked(True)
        tab.apply()
        self.wait(lambda: tab.failed_test() and window.idle())
        self.wait(lambda: tab.problems.code.lines)
        self.save("test-build.png")
        window.close_tab(tab)
        for path, text in VIEWER_FIXED.items():
            (self.viewer / path).write_bytes(text.encode())
        window.show_builds(str(self.viewer))
        self.idle()
        view.build()
        self.wait(lambda: "FrameClock.cpp" in view.output.toPlainText())
        self.wait(lambda: view.status.elapsed.text())
        view.pages.setCurrentIndex(PAGE_OUTPUT)
        self.save("build.png")
        self.wait(lambda: not window.builds.active())
        view.pages.setCurrentIndex(PAGE_SETUP)
        self.save("build-setup.png")
        view.pages.setCurrentIndex(PAGE_PROJECT)
        page = view.project_page
        page.project.setCurrentIndex(page.project.findText("render"))
        page.set_value(SETTINGS["ClCompile/LanguageStandard"], "stdcpp17")
        page.set_value(SETTINGS["ClCompile/WarningLevel"], "Level3")
        self.save("project.png")
        page.discard()
        self.crash()
        self.investigator()
        window.show_patches()

    def crash(self):
        """A program that ended with an access violation."""
        calls = (
            ("Renderer::draw", "render/Renderer.cpp", "++drawn"),
            ("Window::run", "viewer/Window.cpp", "Window::run"),
            ("main", "viewer/main.cpp", "window.run"),
        )
        frames = []
        for name, path, text in calls:
            rows = (self.viewer / path).read_text(encoding="utf-8").split("\n")
            line = next(number for number, row in enumerate(rows, 1) if text in row)
            frames.append(Frame(name, str(self.viewer / path), line, "viewer.exe"))
        frames.append(Frame("invoke_main", module="viewer.exe"))
        frames.append(Frame("BaseThreadInitThunk", module="KERNEL32.DLL"))
        running = SimpleNamespace(
            root=str(self.viewer),
            launch=SimpleNamespace(copy=None),
            tried=False,
            started=time.time() - 9,
            seconds=8,
            lines=[],
        )
        found = Crash("viewer.exe", "Access violation reading 0x18", "0xC0000005", tuple(frames))
        view, programs = self.window.build_view, self.window.programs
        programs._crashes[path_key(self.viewer)] = report_of(running, found)
        view.show_crash(str(self.viewer))
        self.wait(lambda: view.problems.code.lines)
        self.save("crash.png")

    def investigator(self):
        """A branch on which the scale of a value broke five commits ago."""
        names = "GIT_COMMITTER_DATE", "GIT_AUTHOR_DATE"
        os.environ.update(dict.fromkeys(names, f"{int(time.time()) - 600_000} +0000"))
        repo = make_repo(self.folder / "dev", "port-logger", {"README.md": "# port-logger\n"})
        people = ("Mara Lind", "Jonas Weber", "Aiko Tanaka")
        for number, subject in enumerate(LOGGER):
            broken = number >= len(LOGGER) - 5
            (repo / "logger.py").write_text(f"STEP = {number}\n")
            (repo / "check.py").write_text(LOGGER_CHECK.format(broken=broken))
            git(repo, "add", ".")
            person = people[number % 3]
            git(repo, "config", "user.name", person)
            git(repo, "config", "user.email", f"{person.split()[0].lower()}@example.invalid")
            when = f"{int(time.time()) - (len(LOGGER) - number) * 40_000} +0000"
            os.environ.update(dict.fromkeys(names, when))
            git(repo, "commit", "-qm", subject)
        for name in names:
            del os.environ[name]
        window, view = self.window, self.window.build_view
        window.remember_repo(repo)
        command = f"Tests = {sys.executable} check.py"
        window.builds.save_setup(repo, Setup(".", ("Tests|$",), commands=(command,)))
        window.show_builds(str(repo))
        self.idle()
        window.show_page(PAGE_INVESTIGATOR)
        page = view.investigator
        self.wait(lambda: page.list.count() > len(LOGGER))
        page.button.click()
        self.wait(lambda: page.search.culprits)
        self.save("investigator.png")

    def light(self):
        self.app._appearance.choose("light")
        hub, _ = self.open(self.bundle, 2)
        self.window.select_tab(hub)
        self.show_file(hub, "hub.cpp")
        hub.diff.navigate(1)
        self.save("light.png")
        self.app._appearance.choose("dark")

    def pictures(self):
        """A changed texture, and a patch with a password in it."""
        window = self.window
        repo = make_repo(self.folder / "dev", "hud-textures", {"config/server.ini": SERVER})
        texture = repo / "textures/badge.dds"
        texture.parent.mkdir()
        texture.write_bytes(saved(badge(256), "DDS", pixel_format="DXT5"))
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "Add the badge")
        texture.write_bytes(saved(badge(512, "#f5b84d", True), "DDS", pixel_format="DXT5"))
        # put together here, so that no scanner reports this file
        text = SERVER.replace("user = hud", "user = hud\npassword = " + "mV7" + "tQ2xk9")
        (repo / "config/server.ini").write_bytes(text.encode())
        patch = self.folder / "new-badge.patch"
        patch.write_bytes(git(repo, "diff", "--binary"))
        git(repo, "checkout", "--", ".")
        self.store.remember(repo)
        (tab,) = self.open(patch, 1)
        self.show_file(tab, "badge.dds")
        self.save("pictures.png")
        dialog = LeakDialog(window, tab.title(), "commit", tab._leaks[1])
        dialog.show()
        self.save("secrets.png", dialog)
        dialog.close()
        window.close_tab(tab)

    def dialogs(self):
        window = self.window
        settings = SettingsDialog(window, "Commit")
        for key in ONE_CLICK:
            settings.options[key].setChecked(True)
        settings.show()
        self.save("settings.png", settings)
        settings.close()
        settings = SettingsDialog(window, "Hotkeys")
        settings.show()
        self.save("hotkeys.png", settings)
        settings.close()
        kept = window.private_words
        words = ("Blue Harbor", "Ada Winter", "tide-internal.example")
        window.private_words = (WordGroup("Clients", words), WordGroup("Servers", ("10.20.30.40",)))
        settings = SettingsDialog(window, "Private words")
        settings.show()
        self.wait(lambda: settings.words.covered.text() not in ("", "…"))
        self.save("private-words.png", settings)
        settings.close()
        settings = SettingsDialog(window, "Rules")
        settings.show()
        # the fields grow with their patterns first
        for _ in range(5):
            QApplication.processEvents()
        self.save("rules.png", settings)
        settings.close()
        window.private_words = kept
        now = time.time()
        for days, repo, title, commit, subject, pushed, undone in EARLIER:
            self.store.add_history(
                HistoryEntry(
                    now - days * 86400,
                    f"{repo}.patch",
                    str(self.folder / "dev" / repo),
                    title=title,
                    branch="main",
                    files=("src/main.cpp", "README.md"),
                    added=42,
                    removed=17,
                    commit_id=commit,
                    subject=subject,
                    pushed=bool(pushed),
                    undone=bool(undone),
                )
            )
        roots = {Path(root).name: root for root in window.saved_repos()}
        for name, members in (
            ("Game", ("game-tools", "shader-lab")),
            ("Scripts", ("build-scripts",)),
        ):
            found = [roots[member] for member in members if member in roots]
            window.projects.create(name, roots=found)
        window.show_history()
        self.wait(lambda: not window.history_view.busy())
        self.save("history.png")
        window.show_patches()

    def close(self):
        self.window._closing_done = True
        self.window.close()


class BatchStage(Stage):
    """Patch all at work, with patches for several repositories."""

    # repository, file, seconds that its push takes
    PARTS = (
        ("game-client", "app/server/Session.cpp", 0),
        ("map-editor", "app/server/Session.cpp", 0),
        ("audio-mixer", "app/server/Session.cpp", 0),
        ("launcher", "launcher.py", 0),
        ("net-proxy", "proxy.py", 5),
        ("stats-service", "service.py", 0),
        ("shader-cache", "cache.py", 5),
        ("asset-server", "server.py", 0),
    )

    def __init__(self, app, output: Path, folder: Path):
        self.app, self.output, self.folder = app, output, folder
        self.shots: list[Path] = []
        self.store = Store(folder / "settings")
        self.store.set("copy_commit_on_apply", False)
        bundle = folder / "release.zip"
        release, repos = ("Release|x64",), []
        with zipfile.ZipFile(bundle, "w") as archive:
            for number, (name, path, seconds) in enumerate(self.PARTS, 1):
                repo = self._repository(name, path, seconds)
                repos.append(repo)
                body = (repo / path).read_text().replace("4", "5")
                if name == "audio-mixer":
                    body += "#error Voice is not declared\n"
                archive.writestr(f"{number:02}-{name}.patch", changed_patch(repo, {path: body}))
        self.window = MainWindow(self.store, [])
        self.window.resize(1440, 860)
        self.window.show()
        for tab in self.open(bundle, len(self.PARTS)):
            tab.commit_panel.set_message(f"Update {tab.title()}")
        for repo in repos[:3]:
            setup = Setup("app.sln", release, test="off", later_modes=release)
            self.window.builds.save_setup(repo, setup)

    def _repository(self, name: str, path: str, seconds: int) -> Path:
        dev = self.folder / "dev"
        repo = make_repo(dev, name, {"README.md": f"# {name}\n"})
        if path.endswith(".cpp"):
            fill(repo)
            source = repo / path
            source.write_text(f"// {name}\n{source.read_text()}// TAKE_TIME(2.5)\n")
        else:
            (repo / path).write_text(f"# {name}\nLIMIT = 4\n")
        hooks = self.folder / f"{name}-hooks"
        hooks.mkdir()
        if seconds:
            (hooks / "pre-push").write_text(f"#!/bin/sh\nsleep {seconds}\n")
        if name == "asset-server":
            (hooks / "pre-commit").write_text("#!/bin/sh\necho 'Tests failed' >&2\nexit 1\n")
        for hook in hooks.iterdir():
            hook.chmod(0o755)
        git(repo, "config", "core.hooksPath", str(hooks))
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "sample", "--no-verify")
        origin = self.folder / f"{name}.git"
        git(repo, "clone", "-q", "--bare", str(repo), str(origin))
        git(repo, "remote", "add", "origin", str(origin))
        git(repo, "fetch", "-q")
        git(repo, "branch", "-q", "--set-upstream-to=origin/main")
        self.store.remember(repo)
        return repo

    def run(self):
        window = self.window
        Patcher.setattr(PatchAllDialog, "exec", lambda dialog: 1)
        window.patch_all()
        view = window.overview
        self.wait(lambda: any(e.state == "active" for e in view.builds.values()))
        self.wait(lambda: sum(e.state == "done" for e in view.entries) >= 3)
        self.wait(lambda: view.ring._shown > view.ring.value - 0.01)
        self.save("patch-all.png")
        self.wait(lambda: view.over)


def face(back: str, front: str) -> QImage:
    """A head and shoulders, nobody in particular."""
    image = QImage(128, 128, QImage.Format.Format_RGB32)
    image.fill(QColor(back))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(front))
    painter.drawEllipse(40, 24, 48, 52)
    painter.drawEllipse(18, 84, 92, 90)
    painter.end()
    return image


class TeamStage(Stage):
    """The view of the repositories, with a team that works on them."""

    PEOPLE = ("Mara Lind", "Jonas Weber", "Aiko Tanaka", "Sam Okoro")
    # commits of the team, and how many of them were not pulled yet
    REPOS = (
        ("stats-hud", 2, "Show the ping in the lobby", "Speed up the ring buffer"),
        ("map-editor", 3, "Load large maps in parts", "Undo a moved wall", "Keep the zoom"),
        ("launcher", 1, "Retry a broken download", "Remember the last server"),
        ("game-tools", 0, "Read Unicode names", "Split the parser into two files"),
        ("notes-cli", 0, "Sort by date", "Explain the export format"),
        ("shader-lab", 0, "Cache compiled shaders", "Name the line of an error"),
        ("build-scripts", 0, "Update the runners", "Remove an unused step"),
        ("asset-server", 1, "Limit the size of an upload", "Log slow requests"),
        ("net-proxy", 0, "Check the port before connecting", "Close idle sessions"),
    )
    BODY = "The answer of the server came after the first draw, so the value was missing.\n\n"
    BODY += "- one request instead of three\n- the old value stays until the new one is there"

    def __init__(self, app, output: Path, folder: Path):
        self.app, self.output, self.folder = app, output, folder
        self.shots: list[Path] = []
        self.store = Store(folder / "settings")
        self.now = int(time.time())
        for number, (name, waiting, *subjects) in enumerate(self.REPOS):
            self.store.remember(self._repository(number, name, waiting, subjects))
        self.window = MainWindow(self.store, [])
        # two of them have a picture, as on GitHub
        for person, tone, shirt in (("mara", "#5b7fd6", "#f2c9a5"), ("aiko", "#d9775f", "#2f2f38")):
            self.window.avatars._pictures[f"{person}@example.invalid"] = face(tone, shirt)
        self._projects()
        self.window.resize(1440, 860)
        self.window.show()

    def _projects(self):
        projects = self.window.projects
        roots = {Path(root).name: root for root in self.window.saved_repos()}
        for name, members in (
            ("Game", ("stats-hud", "map-editor", "launcher", "shader-lab")),
            ("Server", ("asset-server", "net-proxy")),
            ("Tools", ("game-tools", "build-scripts")),
        ):
            projects.create(name, roots=[roots[member] for member in members])
        projects.set_favorite([roots["stats-hud"], roots["asset-server"]], True)

    def _commit(self, repo: Path, person: str, subject: str, ago: int):
        path = repo / "src" / "client.py"
        path.parent.mkdir(exist_ok=True)
        with path.open("a") as file:
            file.write(f"\n\ndef step_{ago}(value):\n    return value + {ago % 9}\n")
        git(repo, "add", ".")
        mail = f"{person.split()[0].lower()}@example.invalid"
        for role in ("user.name", person), ("user.email", mail):
            git(repo, "config", *role)
        with self._at(ago):
            git(repo, "commit", "-qm", f"{subject}\n\n{self.BODY}")

    @contextlib.contextmanager
    def _at(self, ago: int):
        """Commits are made so many seconds ago."""
        names = "GIT_COMMITTER_DATE", "GIT_AUTHOR_DATE"
        os.environ.update(dict.fromkeys(names, f"{self.now - ago} +0000"))
        try:
            yield
        finally:
            for name in names:
                del os.environ[name]

    def _repository(self, number: int, name: str, waiting: int, subjects) -> Path:
        with self._at(86400 * 20):
            repo = make_repo(self.folder / "dev", name, {"README.md": f"# {name}\n"})
        origin = self.folder / f"{name}.git"
        for i, subject in enumerate(("Add the license", *subjects)):
            ago = (len(subjects) - i) * 5200 + number * 2300 + 400
            ago += 0 if i > len(subjects) - max(1, waiting) else 86400 * (1 + number % 3)
            self._commit(repo, self.PEOPLE[(number + i) % 4], subject, ago)
        git(repo, "clone", "-q", "--bare", str(repo), str(origin))
        git(repo, "remote", "add", "origin", str(origin))
        git(repo, "fetch", "-q")
        git(repo, "branch", "-q", "--set-upstream-to=origin/main")
        if waiting:
            git(repo, "reset", "-q", "--hard", f"HEAD~{waiting}")
        git(repo, "config", "user.name", "Demo")
        git(repo, "config", "user.email", "demo@example.invalid")
        if name == "asset-server":
            (repo / "own.txt").write_text("own\n")
            git(repo, "add", ".")
            with self._at(9000):
                git(repo, "commit", "-qm", "Try another limit")
        if name == "notes-cli":
            (repo / "README.md").write_text("# notes\n")
        return repo

    def run(self):
        self.wait(lambda: self.window.engine and self.window.idle())
        view = self.window.repo_view
        end = time.monotonic() + 1
        self.wait(lambda: view.detail.details and time.monotonic() > end)
        first = view.commits.rows()[2]
        view.commits.setCurrentIndex(view.commits.model().index(2))
        self.wait(lambda: view.detail.details and view.detail.details.commit.oid == first.oid)
        self.wait(lambda: view.detail._reading is None and view.detail.feed.files)
        self.save("repositories.png")
        news = News(
            COMMITS,
            next(r for r in self.window.saved_repos() if Path(r).name == "stats-hud"),
            "Mara Lind",
            "Show the ping in the lobby",
            "Mara Lind",
            "mara@example.invalid",
            more=1,
        )
        toast = Toast(self.window.notifier.message(news))
        toast.adjustSize()
        room = self.window.rect().bottomRight() - toast.rect().bottomRight()
        toast.move(self.window.pos() + room - QPoint(20, 48))
        self.save("notification.png", popup=toast)
        toast.deleteLater()

    def close(self):
        self.window.close()


def main() -> int:
    output = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/images").resolve()
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    # the pictures name the same hotkeys on every computer
    keyboard.detect = lambda: keyboard.of_language("de_DE", "German")
    configure(app)
    os.environ["MSBUILD_STANDIN"] = json.dumps(MISTAKES)
    guard.memory = lambda: guard.Memory(32 * guard.GB, 26 * guard.GB, 40 * guard.GB)
    guard.Container.usage = lambda container: int(6.4 * guard.GB)
    with tempfile.TemporaryDirectory(prefix="flowcodr-demo-") as temporary:
        folder = Path(temporary)
        install_studio(Patcher, folder / "studio")
        stage = Stage(app, output, folder)
        stage.idle()
        stage.review()
        stage.builds()
        stage.pictures()
        stage.dialogs()
        stage.light()
        stage.close()
        batch = BatchStage(app, output, folder / "batch")
        batch.run()
        batch.close()
        team = TeamStage(app, output, folder / "team")
        team.run()
        team.close()
    for shot in (*stage.shots, *batch.shots, *team.shots):
        print(f"Saved {shot}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
