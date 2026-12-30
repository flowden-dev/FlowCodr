"""Reading a patch that no repository fits: whole files if they can be found, else its parts."""

import zipfile

import pytest
from conftest import run
from PySide6.QtCore import QPoint, Qt
from test_review_workflow import wait_idle
from test_ui import make_window, ready

from flowcodr.comparison import compared
from flowcodr.patch import Patch
from flowcodr.preview import Preview, both_sides, hunks_of
from flowcodr.review import TAB_COMPARE
from flowcodr.sources import Source, expand
from flowcodr.storage import Store
from flowcodr.window import MainWindow

OLD = "".join(f"line {i}\n" for i in range(1, 61)).encode()
NEW = OLD.replace(b"line 5\n", b"line five\n").replace(b"line 50\n", b"line 50\nadded\n")


def change(repo, files, *options):
    """A patch that turns the last commit into `files`. The repository stays as it was."""
    for path, data in files.items():
        target = repo / path
        if data is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    run(repo, "add", "-A")
    raw = run(repo, "diff", "--cached", "--binary", "--full-index", *options)
    run(repo, "reset", "-q", "--hard")
    return Patch.parse(raw, "change.patch")


@pytest.fixture
def long(repo):
    (repo / "long.txt").write_bytes(OLD)
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "long file")
    return change(repo, {"long.txt": NEW})


def source(patch, folder=None, **more):
    return Source(patch, None, "key", "place", file=folder and folder / patch.name, **more)


def bundle(folder, patch, files, name="delivery.zip"):
    path = folder / name
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(patch.name, patch.data)
        for member, data in files.items():
            archive.writestr(member, data)
    return path


def rows(work, side="left"):
    return [(line.number, line.text) for line in getattr(compared(work), side)]


@pytest.mark.parametrize("ending", [b"", b"\n"])
@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"a\nb\nc", b"a\nB\nc"),
        (b"a\nb", b"b\nc"),
        (b"", b"a\nb"),
        (b"a\nb", b""),
        (OLD.rstrip(), NEW.rstrip()),
        (OLD.rstrip(), b"first\n" + NEW.rstrip() + b"\nlast"),
    ],
)
@pytest.mark.parametrize("context", ["-U3", "-U0"])
def test_both_sides_follow_from_one(repo, old, new, ending, context):
    old, new = (side + ending if side else side for side in (old, new))
    (repo / "file.txt").write_bytes(old)
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "before")
    hunks = hunks_of(change(repo, {"file.txt": new}, context).files[0])
    assert both_sides(old, hunks, False, True) == (old, new)
    assert both_sides(new, hunks, True, True) == (old, new)
    assert both_sides(old + b"x\ny", hunks, True) is None


def test_a_change_of_the_last_line_break(repo):
    for old, new in ((b"a\nb", b"a\nb\n"), (b"a\nb\n", b"a\nb")):
        (repo / "file.txt").write_bytes(old)
        run(repo, "add", ".")
        run(repo, "commit", "-qm", "before")
        hunks = hunks_of(change(repo, {"file.txt": new}).files[0])
        assert both_sides(old, hunks, False) == (old, new)
        assert both_sides(new, hunks, True) == (old, new)


def test_only_the_patch_shows_the_changed_parts_with_their_numbers(long):
    work = Preview(source(long), long).comparison(0, "Auto")
    shown = compared(work)
    left, right = rows(work), rows(work, "right")
    assert (5, "line 5") in left and (5, "line five") in right
    assert (51, "added") in right and (53, "line 52") in right
    assert (None, "⋯") in left and (30, "line 30") not in left
    assert len(shown.left) == len(shown.right)
    assert len(shown.changes) == 2
    assert shown.right[shown.changes[1]].text == "added"
    assert "Only the changed parts" in shown.remark


def test_the_history_of_a_repository_has_the_whole_file(engine, repo, long):
    (repo / "long.txt").write_bytes(b"something else\n")
    run(repo, "commit", "-qam", "moved on")
    work = Preview(source(long), long, engine.git, (repo,)).comparison(0, "Auto")
    assert (work.before.content, work.after.content) == (OLD, NEW)
    assert compared(work).remark == ""


def test_the_working_file_counts_when_the_history_has_nothing(engine, repo, long, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    run(other, "init", "-q")
    (other / "long.txt").write_bytes(b"new top\n".join([b"", OLD])[8:] + b"new end\n")
    work = Preview(source(long), long, engine.git, (other,)).comparison(0, "Auto")
    assert work.after.content == NEW + b"new end\n"


@pytest.mark.parametrize("inner", ["", "delivery/"])
@pytest.mark.parametrize("place", ["changed-files/", "changed-files/app/"])
def test_a_bundle_has_the_whole_file(tmp_path, long, inner, place):
    path = tmp_path / "delivery.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(f"{inner}change.patch", long.data)
        archive.writestr(f"{inner}changed-files/web/long.txt", b"of another repository\n")
        archive.writestr(f"{inner}{place}long.txt", NEW.replace(b"\n", b"\r\n"))
    found = expand(path).sources[0]
    work = Preview(found, long).comparison(0, "Auto")
    assert (work.before.content, work.after.content) == (OLD, NEW)
    off = Preview(found, long, bundled=False).comparison(0, "Auto")
    assert off.parts and off.before.content is None


def test_an_unpacked_bundle_works_too(tmp_path, long):
    (tmp_path / "changed-files").mkdir()
    (tmp_path / "changed-files" / "long.txt").write_bytes(NEW)
    work = Preview(source(long, tmp_path), long).comparison(0, "Auto")
    assert (work.before.content, work.after.content) == (OLD, NEW)


def test_a_wrong_copy_is_not_used(tmp_path, long):
    path = bundle(tmp_path, long, {"changed-files/long.txt": b"not the result\n"})
    assert Preview(expand(path).sources[0], long).comparison(0, "Auto").parts


def test_added_and_deleted_files_are_complete_in_the_patch(repo, long):
    patch = change(repo, {"long.txt": None, "new/file.py": b"x = 1\n", "empty.txt": b""})
    preview = Preview(source(patch), patch)
    found = {}
    for i, file in enumerate(patch.files):
        work = preview.comparison(i, "Auto")
        assert work.parts is None
        found[file.path] = work.before.content, work.after.content
    assert found == {
        "long.txt": (OLD, None),
        "new/file.py": (None, b"x = 1\n"),
        "empty.txt": (None, b""),
    }


def test_binary_files_and_renames(repo, engine, long):
    (repo / "icon.bin").write_bytes(bytes(range(256)) * 4)
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "icon")
    after = bytes(reversed(range(256)))
    patch = change(repo, {"icon.bin": after, "long.txt": None, "moved.txt": OLD}, "-M")
    index = {file.path: i for i, file in enumerate(patch.files)}
    assert patch.files[index["moved.txt"]].kind == "Renamed"
    alone = Preview(source(patch), patch)
    known = Preview(source(patch), patch, engine.git, (repo,))
    work = known.comparison(index["icon.bin"], "Auto")
    assert (work.before.content, work.after.content) == (bytes(range(256)) * 4, after)
    for preview in (alone, known):
        for i in index.values():
            shown = compared(preview.comparison(i, "Auto"))
            assert shown.left and shown.right


def unmatched(qtbot, tmp_path, repo, patch, path=None):
    store = Store(tmp_path / "prefs")
    store.remember(repo)
    if path is None:
        path = tmp_path / patch.name
        path.write_bytes(patch.data)
    window = MainWindow(store, str(path))
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window.current_tab() is not None, timeout=10000)
    tab = window.current_tab()
    qtbot.waitUntil(lambda: tab.preview is not None and window.idle(), timeout=15000)
    qtbot.waitUntil(lambda: bool(tab.diff.rendered.left), timeout=10000)
    return window, tab


def pick(qtbot, tab, index):
    tab.files.setCurrentItem(tab.files.topLevelItem(index))
    qtbot.waitUntil(lambda: tab._active_render is None, timeout=10000)
    return "\n".join(line.text for line in tab.diff.rendered.right)


def test_every_file_of_a_patch_that_fits_nowhere_can_be_read(qtbot, tmp_path, repo, long):
    patch = change(repo, {"long.txt": NEW, "extra.txt": b"brand new\n"})
    (repo / "long.txt").write_bytes(b"something else\n")
    run(repo, "commit", "-qam", "moved on")
    window, tab = unmatched(qtbot, tmp_path, repo, patch)
    assert tab.tabs.currentIndex() == TAB_COMPARE
    assert tab.review is None
    assert "atch" in tab.status_label.text()
    texts = [pick(qtbot, tab, i) for i in range(len(patch.files))]
    assert "brand new" in texts[0] and "line five" in texts[1] and "line 30" in texts[1]
    assert tab.next_change.isEnabled()
    # reading never makes the patch ready to apply
    assert not tab.ack.isEnabled() and not tab.apply_button.isEnabled()
    assert not tab.ready_to_apply()
    assert not tab._reviewed
    assert (repo / "long.txt").read_bytes() == b"something else\n"
    # with the right files back it is an ordinary review
    run(repo, "reset", "-q", "--hard", "HEAD~1")
    tab.check()
    qtbot.waitUntil(lambda: tab.review is not None and window.idle(), timeout=10000)
    assert tab.preview is None


def test_an_applied_and_committed_patch_can_be_read(qtbot, tmp_path, repo, long):
    (repo / "long.txt").write_bytes(NEW)
    run(repo, "commit", "-qam", "applied")
    _window, tab = unmatched(qtbot, tmp_path, repo, long)
    assert "Already applied" in tab.status_label.text()
    assert tab.tabs.currentIndex() == TAB_COMPARE
    assert len(tab.diff.rendered.left) == len(NEW.splitlines())
    assert tab.diff.rendered.changes


def test_a_patch_can_be_read_without_any_repository(qtbot, tmp_path, repo, long):
    path = tmp_path / "change.patch"
    path.write_bytes(long.data)
    window = MainWindow(Store(tmp_path / "empty"), str(path))
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: bool(window.tabs() and window.current_tab().preview), timeout=10000)
    tab = window.current_tab()
    assert "line five" in pick(qtbot, tab, 0)
    assert tab.status_label.text() == "No repository added"


def test_the_setting_for_the_bundled_files(qtbot, tmp_path, repo, long):
    lone = tmp_path / "lone"
    lone.mkdir()
    run(lone, "init", "-q")
    path = bundle(tmp_path, long, {"changed-files/long.txt": NEW})
    window, tab = unmatched(qtbot, tmp_path, lone, long, path)
    assert "line 30" in pick(qtbot, tab, 0)
    window._options["use_changed_files"] = False
    tab.refresh_preview()
    qtbot.waitUntil(lambda: tab._active_render is None, timeout=10000)
    text = pick(qtbot, tab, 0)
    assert "line five" in text and "line 30" not in text


def test_the_button_for_claude_ends_at_the_right_edge(qtbot, tmp_path, repo, long):
    (repo / "long.txt").write_bytes(b"something else\n")
    run(repo, "commit", "-qam", "moved on")
    window, tab = unmatched(qtbot, tmp_path, repo, long)
    action = tab.status.action
    assert action.isVisible()
    assert window.width() - action.mapTo(window, QPoint(action.width(), 0)).x() == 12
    menu = window.menu_button.menu()
    entry = next(a for a in menu.actions() if a.text() == "Copy a problem for Claude")
    menu.aboutToShow.emit()
    assert not entry.isVisible()
    menu.aboutToHide.emit()
    # a hidden entry would lose its hotkey
    assert entry.isVisible()


def test_the_squares_always_fill_two_lines(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    wait_idle(qtbot, window)
    strip = window.current_tab().scan_strip
    sizes = []
    for count in (1, 20, 21, 50):
        strip.set_results([(f"r{i}", f"r{i}", "conflict", "") for i in range(count)])
        sizes.append((len(strip.cells), strip.rest(), strip.sizeHint().height()))
        strip.resize(strip.sizeHint())
        assert not strip.grab().isNull()
    assert [size[:2] for size in sizes] == [(1, 0), (20, 0), (20, 1), (20, 30)]
    assert len({size[2] for size in sizes}) == 1
    assert [cell[0] for cell in strip.cells] == [f"r{i}" for i in range(20)]
    # the chosen repository is always there, and the others keep their places
    strip.set_selected("r44")
    assert [cell[0] for cell in strip.cells] == [*(f"r{i}" for i in range(19)), "r44"]
    wanted = []
    strip.more_wanted.connect(lambda: wanted.append(True))
    qtbot.mouseClick(strip, Qt.MouseButton.LeftButton, pos=strip._rest_area().center())
    assert wanted
