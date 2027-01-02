from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from flowcodr.integration import launch_command
from flowcodr.storage import HistoryEntry, Store
from flowcodr.util import atomic_write


def test_saved_history_is_unique_and_forget_preserves_repository(tmp_path):
    store = Store(tmp_path / "prefs")
    repo = tmp_path / "repo"
    repo.mkdir()
    file = repo / "important.txt"
    file.write_text("keep")
    store.remember(repo)
    store.remember(repo / ".")
    assert store.repos() == [str(repo)]
    store.forget(repo)
    assert store.repos() == []
    assert file.read_text() == "keep"


def test_concurrent_settings_writes_do_not_lose_other_keys(tmp_path):
    store = Store(tmp_path / "prefs")
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda i: store.set(f"key{i}", i), range(30)))
    assert all(store.get(f"key{i}") == i for i in range(30))


def test_atomic_save_replaces_complete_file(tmp_path):
    path = tmp_path / "patch.patch"
    path.write_bytes(b"old")
    atomic_write(path, b"new")
    assert path.read_bytes() == b"new"
    assert list(tmp_path.iterdir()) == [path]


def test_explorer_command_quotes_placeholder_and_paths():
    result = launch_command(
        [r"C:\Program Files\Python\pythonw.exe", r"C:\Tools & Stuff\launch.pyw"]
    )
    assert (
        result == '"C:\\Program Files\\Python\\pythonw.exe" "C:\\Tools & Stuff\\launch.pyw" -- "%1"'
    )


def test_conflicting_setup_modes_are_rejected_before_any_actions(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    env = os.environ.copy()
    env["FLOWCODR_DATA"] = str(tmp_path / "never-created")
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    result = subprocess.run(
        [sys.executable, "-m", "flowcodr", "--smoke-test", "--install-menu"],
        env=env,
        capture_output=True,
        timeout=10,
    )
    assert result.returncode == 2
    assert not (tmp_path / "never-created").exists()


def test_damaged_preferences_are_set_aside(tmp_path):
    folder = tmp_path / "prefs"
    folder.mkdir()
    (folder / "preferences.sqlite3").write_bytes(b"this is not a database" * 100)
    store = Store(folder)
    assert store.recovered and store.recovered.read_bytes().startswith(b"this is not")
    store.remember(tmp_path)
    assert store.repos() == [str(tmp_path.resolve())]


def test_settings_and_recovery_copies_move_from_the_old_folder(tmp_path, monkeypatch):
    import flowcodr.storage as storage

    for name in storage.DATA_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    legacy = storage.legacy_directories()[-1]
    old = Store(legacy)
    old.set("git", "C:/Git/cmd/git.exe")
    old.remember(tmp_path)
    (legacy / "backups").mkdir()
    (legacy / "backups" / "copy.zip").write_bytes(b"zip")
    old.add_history(HistoryEntry(1.0, "a.patch", "/r", backup=str(legacy / "backups/copy.zip")))
    old.add_history(HistoryEntry(2.0, "b.patch", "/r", backup=str(tmp_path / "other/b.zip")))
    store = Store()
    assert store.folder == storage.data_directory() != legacy
    # the history finds its recovery copies in the new folder
    assert {entry.patch: Path(entry.backup) for entry in store.history()} == {
        "a.patch": store.folder / "backups/copy.zip",
        "b.patch": tmp_path / "other/b.zip",
    }
    assert store.migrated == legacy
    assert store.get("git") == "C:/Git/cmd/git.exe"
    assert store.repos() == [str(tmp_path)]
    assert (store.folder / "backups" / "copy.zip").read_bytes() == b"zip"
    assert (legacy / "preferences.sqlite3").is_file()
    again = Store()
    assert again.migrated is None
    store.set("git", "new")
    assert Store().get("git") == "new"


def test_data_override_skips_migration(tmp_path, monkeypatch):
    import flowcodr.storage as storage

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    Store(storage.legacy_directories()[-1]).set("git", "old")
    monkeypatch.setenv("FLOWCODR_DATA", str(tmp_path / "isolated"))
    store = Store()
    assert store.folder == tmp_path / "isolated"
    assert store.get("git") is None
    assert store.migrated is None


def test_settings_are_read_once_and_follow_other_programs(tmp_path, monkeypatch):
    store, other = Store(tmp_path), Store(tmp_path)
    store.set("theme", "dark")
    store.remember(tmp_path / "one")
    assert store.get("theme") == "dark" and len(store.repos()) == 1
    opened = []
    connect = Store.connect
    monkeypatch.setattr(Store, "connect", lambda self: opened.append(self) or connect(self))
    for _ in range(50):
        assert store.get("theme") == "dark" and store.get("nothing", 5) == 5
        assert len(store.repos()) == 1
    assert opened == []
    # own changes count at once, those of another process after a moment
    store.set("theme", "light")
    store.forget(tmp_path / "one")
    assert store.get("theme") == "light" and store.repos() == []
    other.set("theme", "system")
    other.remember(tmp_path / "two")
    monkeypatch.setattr("flowcodr.storage.LOOK_AGAIN", 0)
    assert store.get("theme") == "system" and len(store.repos()) == 1


def test_a_changed_list_from_the_store_is_a_copy(tmp_path):
    store = Store(tmp_path)
    store.set("places", ["a"])
    store.get("places").append("b")
    store.repos().append("c")
    assert store.get("places") == ["a"] and store.repos() == []


@pytest.mark.parametrize(
    "saved, default, expected",
    [
        ("yes", True, True),
        (1, False, False),
        (True, 11, 11),
        (11.5, 11, 11.5),
        ({"a": 1}, "", ""),
        ("abc", {}, {}),
        (None, [], []),
        ([1], [], [1]),
        # without a default the caller has to look
        ({"a": 1}, None, {"a": 1}),
    ],
)
def test_a_value_of_another_kind_counts_as_damaged(tmp_path, saved, default, expected):
    store = Store(tmp_path)
    store.set("key", saved)
    assert store.get("key", default) == expected


def test_a_value_that_is_no_json(tmp_path):
    store = Store(tmp_path)
    with store.connect() as db:
        db.execute("INSERT INTO settings VALUES ('theme', 'dark')")
    assert Store(tmp_path).get("theme", "system") == "system"
