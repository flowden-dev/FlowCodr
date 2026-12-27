"""Patch all: one question, then every open patch is applied, committed and pushed."""

import pytest
from conftest import run
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel
from test_flow_after_push import bundle  # noqa: F401
from test_reports import parts, switch  # noqa: F401
from test_tabs import diff, open_window
from test_update_flow import Team, diverged, settle, team, text  # noqa: F401

from patch2repo.dialogs import PatchAllDialog
from patch2repo.review import TAB_NOTES
from patch2repo.storage import Store


@pytest.fixture
def answer(monkeypatch):
    """Answers the question with a key and keeps what it said."""
    seen = []

    def use(key=Qt.Key.Key_Return):
        def ask(dialog):
            dialog.show()
            seen.append(
                [label.text() for label in dialog.findChildren(QLabel) if label.text().strip()]
            )
            from PySide6.QtTest import QTest

            QTest.keyClick(dialog, key)
            return dialog.result()

        monkeypatch.setattr(PatchAllDialog, "exec", ask)
        return seen

    return use


def start(qtbot, store, *paths, count):
    window = open_window(qtbot, store, *paths)
    qtbot.waitUntil(lambda: window.idle() and window.tab_count() == count, timeout=20000)
    return window


def on_server(repo):
    return run(repo, "rev-parse", "HEAD") == run(repo, "rev-parse", "@{u}")


def test_one_click_and_enter_do_everything(qtbot, tmp_path, parts, answer):  # noqa: F811
    archive, store = parts
    store.set("stay_for_notes", False)
    window = start(qtbot, store, archive, count=2)
    assert not window.option("commit_after_apply") and not window.option("close_after_apply")
    seen = answer()
    button = window.patch_all_button
    assert button.text().strip() == "Patch all"
    for tab in window.tabs():
        tab._reviewed.clear()
    assert button.isVisible() and button.isEnabled()
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=30000)
    assert "Apply, commit and push 2 patches?" in seen[0]
    assert any("2 of 2 files not reviewed" in line for line in seen[0])
    for name, subject in (("alpha", "Alpha returns two"), ("beta", "Beta returns two")):
        assert on_server(tmp_path / name)
        assert run(tmp_path / name, "log", "-1", "--format=%s").decode().strip() == subject


def test_notes_keep_the_window_open(qtbot, tmp_path, parts, answer):  # noqa: F811
    window = start(qtbot, parts[1], parts[0], count=2)
    answer()
    qtbot.keyClick(
        window,
        Qt.Key.Key_Return,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=30000)
    assert window.isVisible()
    assert window.current_tab().tabs.currentIndex() == TAB_NOTES
    assert on_server(tmp_path / "alpha") and on_server(tmp_path / "beta")


def test_escape_changes_nothing(qtbot, tmp_path, parts, answer):  # noqa: F811
    window = start(qtbot, parts[1], parts[0], count=2)
    answer(Qt.Key.Key_Escape)
    window.patch_all_button.click()
    QApplication.processEvents()
    assert window.idle() and window._batch is None
    assert not any(tab.ack.isChecked() for tab in window.tabs())
    for name in ("alpha", "beta"):
        assert run(tmp_path / name, "status", "--porcelain") == b""
        assert run(tmp_path / name, "rev-list", "--count", "HEAD").strip() == b"1"


def test_what_cannot_go_is_named_and_stays_open(qtbot, bundle, answer):  # noqa: F811
    bundle.store.remember(bundle.maps)
    window = start(qtbot, bundle.store, bundle.archive, count=3)
    for tab in window.tabs():
        if tab.title() != "maps.patch":
            tab.commit_panel.editor.setPlainText("Return two")
    seen = answer()
    window.patch_all()
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=30000)
    assert "Apply, commit and push 1 patch?" in seen[0]
    assert "Left out, commit message missing" in seen[0]
    assert "Left out, does not match player" in seen[0]
    assert {tab.title() for tab in window.tabs()} == {"maps.patch", "player.patch"}
    assert window.current_tab().status.result.text() == "editor pushed"
    assert on_server(bundle.editor)
    assert run(bundle.maps, "status", "--porcelain") == b""


def test_no_question_without_a_usable_patch(qtbot, bundle, answer):  # noqa: F811
    window = start(qtbot, bundle.store, bundle.archive, count=3)
    seen = answer()
    assert not window.patch_all_button.isEnabled()
    window.patch_all()
    assert seen == []
    assert window.current_tab().status_label.text() == "No patch to apply"


def folder_of(tmp_path, patches, name="part"):
    folder = tmp_path / "several"
    folder.mkdir()
    for i, data in enumerate(patches):
        (folder / f"{i}-{name}.patch").write_bytes(data)
    return folder


def store_of(tmp_path, *teams):
    store = Store(tmp_path / "prefs")
    for one in teams:
        store.remember(one.repo)
    return store


def messages(window):
    for i, tab in enumerate(window.tabs()):
        tab.commit_panel.editor.setPlainText(f"Part {i}")


def test_parts_that_build_on_each_other(qtbot, tmp_path, team, answer):  # noqa: F811
    first = diff(team.repo, {"main.txt": text({5: "one"})})
    second = team.patch({5: "two"}, base=text({5: "one"}))
    window = start(qtbot, store_of(tmp_path, team), folder_of(tmp_path, [first, second]), count=2)
    messages(window)
    assert window.tabs()[1].review is None
    seen = answer()
    window.patch_all()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=30000)
    assert "Apply, commit and push 2 patches?" in seen[0]
    assert team.on_server()[:2] == ["Part 1", "Part 0"]


@pytest.mark.parametrize("line", [20, 5])
def test_an_outdated_repository_is_updated_first(
    qtbot,
    tmp_path,
    team,  # noqa: F811
    answer,
    line,
):
    """Line 20 is elsewhere in the same file. With line 5 the patch only fits the newer version."""
    base = text({5: "team"}) if line == 5 else None
    patches = [team.patch({5: "patched"}, base=base) if base else team.patch({5: "patched"})]
    patches.append(team.patch({40: "more"}))
    team.team_pushes({line: "team"}, "main.txt")
    window = start(qtbot, store_of(tmp_path, team), folder_of(tmp_path, patches, "app"), count=2)
    messages(window)
    answer()
    window.patch_all()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=30000)
    assert team.on_server()[:3] == ["Part 1", "Part 0", "Teamwork"]


@pytest.mark.parametrize("trouble", ["offline", "diverged"])
def test_a_repository_that_cannot_be_pushed_is_left_alone(qtbot, tmp_path, answer, trouble):
    good, bad = Team(tmp_path, "good"), Team(tmp_path, "bad")
    for one in (good, bad):
        run(one.repo, "mv", "main.txt", f"{one.repo.name}.txt")
        run(one.repo, "commit", "-qm", "Rename")
        run(one.repo, "push", "-q")
    patches = [bad.patch({5: "patched"}, "bad.txt"), good.patch({5: "patched"}, "good.txt")]
    bad.goes_offline() if trouble == "offline" else diverged(bad)
    window = start(qtbot, store_of(tmp_path, good, bad), folder_of(tmp_path, patches), count=2)
    messages(window)
    before = run(bad.repo, "rev-parse", "HEAD")
    answer()
    window.patch_all()
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=30000)
    (left,) = window.tabs()
    assert left.title() == "0-part.patch"
    assert left.stage == "review"
    assert "Not applied: bad" in left.status_label.text()
    assert run(bad.repo, "rev-parse", "HEAD") == before
    assert run(bad.repo, "status", "--porcelain", "-uno") == b""
    assert good.on_server()[0] == "Part 1"


def test_a_failed_commit_stops_the_rest(qtbot, tmp_path, parts, answer):  # noqa: F811
    window = start(qtbot, parts[1], parts[0], count=2)
    first, second = window.tabs()
    hooks = tmp_path / "no-hooks"
    hook = hooks / "pre-commit"
    hook.write_text("#!/bin/sh\necho no >&2\nexit 1\n")
    hook.chmod(0o755)
    answer()
    window.patch_all()
    qtbot.waitUntil(lambda: window._batch is None and window.idle(), timeout=30000)
    assert window.isVisible() and window.tab_count() == 2
    assert window.current_tab() is first
    assert (first.stage, second.stage) == ("applied", "review")
    hook.unlink()
    window.patch_all()
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=30000)
    assert on_server(tmp_path / "alpha") and on_server(tmp_path / "beta")


def test_repositories_for_other_programs_are_included(qtbot, tmp_path, parts, answer):  # noqa: F811
    archive, store = parts
    store.set("commit_elsewhere", [str(tmp_path / "alpha")])
    window = start(qtbot, store, archive, count=2)
    answer()
    window.patch_all()
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=30000)
    assert on_server(tmp_path / "alpha") and on_server(tmp_path / "beta")


def test_a_patch_that_is_already_there_does_not_hold_the_window(
    qtbot,
    tmp_path,
    parts,  # noqa: F811
    answer,
):
    archive, store = parts
    store.set("stay_for_notes", False)
    repo = tmp_path / "beta"
    (repo / "main.cpp").write_text("// beta\nint main() {\n    return 2;\n}\n")
    run(repo, "commit", "-qam", "Did it myself")
    run(repo, "push", "-q")
    window = start(qtbot, store, archive, count=2)
    seen = answer()
    window.patch_all()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=30000)
    assert "Apply, commit and push 1 patch?" in seen[0]
    assert not any("beta" in line for line in seen[0])
    assert on_server(tmp_path / "alpha")
