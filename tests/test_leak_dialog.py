"""Where the secret check stops a patch, and what its dialog does."""

import pytest
from conftest import run
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QPushButton
from test_commit import make_patch
from test_leaks import ANTHROPIC, GITHUB
from test_review_workflow import wait_idle
from test_status_bar import connected
from test_ui import make_window, ready

from flowcodr.dialogs import LeakDialog
from flowcodr.patch import Patch

LEFT = Qt.MouseButton.LeftButton


@pytest.fixture
def leaky(repo):
    def change():
        (repo / "hello.cpp").write_text(
            f'int main() {{\n    return 2;\n}}\nauto key = "{GITHUB}";\n'
        )

    return Patch.parse(make_patch(repo, change), "keys.patch")


@pytest.fixture
def answers(monkeypatch):
    """Answer the dialog like a user. Collects what it showed."""
    seen, plan = [], []

    def execute(dialog):
        def act():
            texts = [button.text() for button in dialog.findChildren(QPushButton)]
            seen.append((dialog.kind, len(dialog.rows), texts))
            plan.pop(0)(dialog) if plan else dialog.reject()

        QTimer.singleShot(0, act)
        return original(dialog)

    original = LeakDialog.exec
    monkeypatch.setattr(LeakDialog, "exec", execute)
    return seen, plan


def opened(qtbot, tmp_path, repo, patch, *options):
    connected(tmp_path, repo)
    window = make_window(qtbot, tmp_path, repo, patch)
    for key in options:
        window.set_option(key, True)
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    tab.commit_panel.set_message("Add a key")
    tab.ack.setChecked(True)
    return window, tab


def test_the_review_points_to_the_line(qtbot, tmp_path, repo, leaky):
    window, tab = opened(qtbot, tmp_path, repo, leaky)
    assert tab.status_label.text() == "Possible secret in hello.cpp:4"
    assert GITHUB not in tab.diagnostics.toPlainText()
    qtbot.mouseClick(tab.status.action, LEFT)
    assert tab.diff.right.textCursor().blockNumber() == 3


def test_apply_asks_before_anything_is_written(qtbot, tmp_path, repo, leaky, answers):
    seen, plan = answers
    window, tab = opened(qtbot, tmp_path, repo, leaky)
    before = (repo / "hello.cpp").read_bytes()
    tab.apply()
    wait_idle(qtbot, window)
    assert seen[0][:2] == ("apply", 1) and "Apply anyway" in seen[0][2]
    assert (repo / "hello.cpp").read_bytes() == before
    assert not tab._doing and tab.stage == "review"
    plan.append(lambda dialog: dialog.accept())
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab.stage == "applied" and window.idle(), timeout=15000)
    # one question per patch is enough
    tab.commit()
    qtbot.waitUntil(lambda: tab.stage == "committed" and window.idle(), timeout=15000)
    assert len(seen) == 2


def test_one_answer_lasts_until_the_push(qtbot, tmp_path, repo, leaky, answers):
    seen, plan = answers
    options = "commit_after_apply", "push_after_commit"
    window, tab = opened(qtbot, tmp_path, repo, leaky, *options)
    tab.apply()
    qtbot.waitUntil(lambda: bool(seen) and window.idle(), timeout=15000)
    assert seen[0][0] == "apply" and tab.stage == "review"
    assert run(repo, "log", "--format=%s").decode().split() == ["base"]
    plan.append(lambda dialog: dialog.accept())
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab.stage == "pushed" and window.idle(), timeout=15000)
    assert len(seen) == 2


def test_a_secret_in_the_message_is_found_by_the_commit(qtbot, tmp_path, repo, patch, answers):
    """The patch was fine, so the question comes before the commit."""
    seen, _ = answers
    window, tab = opened(qtbot, tmp_path, repo, patch, "commit_after_apply")
    tab.commit_panel.set_message(f"Use {GITHUB}")
    tab.apply()
    qtbot.waitUntil(lambda: bool(seen) and window.idle(), timeout=15000)
    assert seen[0][:2] == ("commit", 1) and tab.stage == "applied"
    assert run(repo, "log", "--format=%s").decode().split() == ["base"]


def test_push_finds_the_commit_of_another_program(qtbot, tmp_path, repo, patch, answers):
    seen, plan = answers
    options = "commit_after_apply", "push_after_commit"
    window, tab = opened(qtbot, tmp_path, repo, patch, *options)
    (repo / "other.py").write_text(f'KEY = "{ANTHROPIC}"\n')
    run(repo, "add", "other.py")
    run(repo, "commit", "-qm", "elsewhere")
    tab.apply()
    qtbot.waitUntil(lambda: bool(seen) and window.idle(), timeout=15000)
    assert seen == [("push", 1, seen[0][2])] and "Push anyway" in seen[0][2]
    assert tab.stage == "committed" and tab.can_push()


def test_ignored_findings_are_remembered_without_the_value(qtbot, tmp_path, repo, leaky, answers):
    seen, plan = answers

    def ignore(dialog):
        next(b for b in dialog.findChildren(QPushButton) if b.text() == "Ignore").click()
        QApplication.processEvents()
        assert dialog.go.text() == "Apply" and dialog.title.text() == "Nothing found"
        dialog.go.click()

    plan.append(ignore)
    window, tab = opened(qtbot, tmp_path, repo, leaky, "commit_after_apply")
    tab.apply()
    qtbot.waitUntil(lambda: tab.stage == "committed" and window.idle(), timeout=15000)
    saved = window.store.get("ignored_secrets")
    assert len(saved) == 1 and GITHUB not in str(saved)
    assert window._read_ignored() == set(saved)


def test_switched_off_it_never_asks(qtbot, tmp_path, repo, leaky, answers):
    from flowcodr.storage import Store

    Store(tmp_path / "prefs").set("check_secrets", False)
    window, tab = opened(qtbot, tmp_path, repo, leaky, "commit_after_apply")
    assert "secret" not in tab.status_label.text()
    tab.apply()
    qtbot.waitUntil(lambda: tab.stage == "committed" and window.idle(), timeout=15000)
    assert not answers[0]


def test_a_check_that_fails_asks_too(qtbot, tmp_path, repo, patch, answers, monkeypatch):
    from flowcodr.engine import Engine
    from flowcodr.git import GitError

    def broken(*_):
        raise GitError("Git output exceeded its limit")

    monkeypatch.setattr(Engine, "leaks_in_commit", broken)
    window, tab = opened(qtbot, tmp_path, repo, patch, "commit_after_apply")
    tab.apply()
    qtbot.waitUntil(lambda: bool(answers[0]) and window.idle(), timeout=15000)
    assert answers[0][0][:2] == ("commit", 0) and "Commit anyway" in answers[0][0][2]
    assert tab.stage == "applied"
