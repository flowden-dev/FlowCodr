"""Opening many patches at once: the window stays usable and the patch in front goes first."""

from types import SimpleNamespace

from conftest import run
from test_tabs import all_ready, endless_scan, open_window, two  # noqa: F401

from flowcodr import schedule
from flowcodr.dialogs import SettingsDialog
from flowcodr.engine import Engine
from flowcodr.patch import Patch


def tab(scope=None, waits=False):
    return SimpleNamespace(job_scope=lambda: scope, waits_for_check=lambda: waits)


def test_only_a_few_patches_are_checked_behind_the_front_one(monkeypatch):
    monkeypatch.setattr(schedule, "CHECK_LANES", 2)
    front, running, third, fourth = tab(), tab(("scan", "")), tab(("read", "a")), tab()
    assert schedule.has_check_lane(fourth, [front, running, fourth], front)
    assert not schedule.has_check_lane(fourth, [front, running, third, fourth], front)
    # the one in front never waits
    assert schedule.has_check_lane(fourth, [front, running, third, fourth], fourth)
    # and nobody starts before it is done
    front = tab(("scan", ""), waits=True)
    assert not schedule.has_check_lane(fourth, [front, fourth], front)
    assert schedule.has_check_lane(fourth, [fourth], None)


def test_settings_open_while_patches_are_checked(qtbot, two, endless_scan, monkeypatch):  # noqa: F811
    window = open_window(qtbot, two.store, two.archive)
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.tabs()[0].busy(), timeout=10000)

    def change(dialog):
        dialog.options["commit_after_apply"].setChecked(True)
        return 0

    monkeypatch.setattr(SettingsDialog, "exec", change)
    window.settings()
    qtbot.waitUntil(lambda: window.option("commit_after_apply"), timeout=10000)
    assert two.store.get("commit_after_apply") is True
    # the scan went on
    assert window.tabs()[0].busy() and not endless_scan
    window.close()


def test_the_selected_patch_takes_over(qtbot, two, endless_scan):  # noqa: F811
    window = open_window(qtbot, two.store, two.archive)
    qtbot.waitUntil(
        lambda: window.tab_count() == 2 and window.tabs()[0]._job is not None, timeout=10000
    )
    first, second = window.tabs()
    assert first._job is not None and second._job is None
    window.select_tab(second)
    assert second._job is not None
    window.close()


def test_a_repository_added_during_a_scan_is_scanned_too(qtbot, two, monkeypatch):  # noqa: F811
    asked = []
    detect = Engine.detect

    def watch(self, folders, patch):
        asked.append((patch.name, len(folders)))
        return detect(self, folders, patch)

    monkeypatch.setattr(Engine, "detect", watch)
    two.store.forget(two.alpha)
    window = open_window(qtbot, two.store, two.archive)
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.tabs()[1].busy(), timeout=10000)
    two.store.remember(two.alpha)
    window.repos_changed()
    first, second = all_ready(qtbot, window, 2)
    assert second.review.repo.root == two.alpha
    # a patch that has found its repository does not look again
    assert [name for name, _ in asked].count("02-beta.patch") == 1


def test_scans_share_what_they_know_about_a_repository(engine, repo, patch, monkeypatch):
    asked = []
    state = Engine.repo_state

    def watch(self, folder):
        asked.append(folder)
        return state(self, folder)

    monkeypatch.setattr(Engine, "repo_state", watch)
    assert engine.probe(repo, patch).status == "ready"
    assert engine.probe(repo, patch).status == "ready"
    assert len(asked) == 1
    # a commit from another program counts
    (repo / "new.txt").write_text("x\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "more")
    assert engine.probe(repo, patch).status == "ready"
    assert len(asked) == 2
    # the check of the chosen repository always asks Git
    assert isinstance(engine.review(repo, patch).patch, Patch)
    assert len(asked) > 2
