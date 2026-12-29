"""Looking up code in patches that are in the repository already."""

import pytest
from conftest import run
from test_code_tools import CALLER, HEADER, NEW_HEADER, NEW_SOURCE, SOURCE, answered, show, spot
from test_review_workflow import wait_idle

from flowcodr.engine import Landed, PatchError
from flowcodr.patch import Patch
from flowcodr.storage import Store
from flowcodr.window import MainWindow


@pytest.fixture
def history(repo, tmp_path):
    """A repository where the patch was committed, and its files changed again later."""

    def put(files, message):
        for name, text in files.items():
            (repo / name).write_text(text, newline="\n")
        run(repo, "add", ".")
        run(repo, "commit", "-qm", message)

    put({"hub.hpp": HEADER, "hub.cpp": SOURCE, "main.cpp": CALLER}, "hub")
    put({"hub.hpp": NEW_HEADER, "hub.cpp": NEW_SOURCE}, "Keep the newest value")
    raw = run(repo, "diff", "--binary", "HEAD~1", "HEAD")
    later = {
        "hub.hpp": NEW_HEADER.replace("bool force", "bool forced"),
        "hub.cpp": NEW_SOURCE.replace("force", "forced").replace("done", "all done"),
    }
    put(later, "Rename a parameter")
    file = tmp_path / "old.patch"
    file.write_bytes(raw)
    return file


def look_up(qtbot, tab, what, needle, name):
    row, column = spot(tab, needle)
    tab.tools.look_up(what, True, row, column + needle.index(name) + 1, False)
    qtbot.waitUntil(lambda: answered(tab), timeout=10000)
    return tab.tools.inspectors.current()


def opened(qtbot, tmp_path, repo, file):
    store = Store(tmp_path / "data")
    store.remember(repo)
    window = MainWindow(store, [str(file)])
    qtbot.addWidget(window)
    window.resize(1400, 860)
    window.show()
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=20000)
    wait_idle(qtbot, window)
    return window


def test_names_are_found_in_a_patch_from_the_history(qtbot, tmp_path, repo, history):
    window = opened(qtbot, tmp_path, repo, history)
    tab = window.current_tab()
    short = run(repo, "rev-parse", "--short", "HEAD~1").decode().strip()
    assert tab.status_label.text() == f"Already applied in {short}, changed since then"
    assert tab.review is None and tab.nothing_left()
    assert tab.declaration_button.isEnabled() and tab.references_button.isEnabled()
    show(qtbot, window, "hub.cpp")
    page = look_up(qtbot, tab, "declaration", "Hub::record", name="record")
    # the state of the patch, not the one of today
    best = page.found.declarations[0]
    assert best.path in ("hub.hpp", "hub.cpp") and "bool force" in best.signature
    assert "bool force)" in page.code.toPlainText()
    page = look_up(qtbot, tab, "references", "Hub::record", name="record")
    assert {place.path for place in page.found.references} >= {"main.cpp", "hub.cpp"}


def test_the_commit_of_a_patch_is_named(engine, repo, history):
    patch = Patch.parse(history.read_bytes(), "old.patch")
    with pytest.raises(Landed) as caught:
        engine.examine(repo, patch)
    assert caught.value.commit.subject == "Keep the newest value"
    # a patch that no commit has simply does not fit
    changed = history.read_bytes().replace(b"..", b"..0", 1)
    with pytest.raises(PatchError) as caught:
        engine.examine(repo, Patch.parse(changed, "other.patch"))
    assert not isinstance(caught.value, Landed)
