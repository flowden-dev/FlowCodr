"""Which repositories changed since they were read. The part that talks to Windows is tested on
Windows, the rest with a stand-in."""

import struct
import sys
import time

import pytest

from flowcodr.watcher import MOST, Watcher, changed_names, matters


class Source:
    """What Windows does, by hand."""

    def start(self, watcher):
        self.watcher, self.wanted, self.closed = watcher, {}, False

    def watch(self, wanted):
        for key in wanted.keys() - self.wanted.keys():
            self.watcher.began(key)
        self.wanted = wanted

    def close(self):
        self.closed = True


def answer(*names: str) -> bytes:
    """As ReadDirectoryChangesW writes it."""
    parts = []
    for at, name in enumerate(names):
        data = name.encode("utf-16-le")
        size = 12 + len(data)
        size += -size % 4
        step = size if at < len(names) - 1 else 0
        parts.append((struct.pack("<III", step, 3, len(data)) + data).ljust(size, b"\0"))
    return b"".join(parts)


def test_the_answer_of_windows():
    names = ["src\\hub.cpp", "ünder.txt", ".git\\index"]
    assert changed_names(answer(*names)) == names
    assert changed_names(b"") == [] and changed_names(b"short") == []


def test_what_counts_as_a_change():
    assert matters(["src\\a.cpp"]) and matters([".git\\HEAD"]) and matters([".git\\index"])
    # a fetch only brings objects, and the list of commits does not depend on them
    assert not matters([".git\\objects\\ab\\cd", ".GIT\\Objects\\pack\\x"])
    assert matters([".git\\objects\\ab\\cd", "new.txt"])
    # too many changes to name them
    assert matters([])


def test_numbers_only_move_for_their_own_repository(tmp_path):
    source = Source()
    watcher = Watcher(source)
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    watcher.watch([a, b])
    first, second = watcher.number(a), watcher.number(b)
    assert None not in (first, second) and first != second
    key = next(key for key, root in source.wanted.items() if root == a)
    watcher.moved(key)
    assert watcher.number(a) != first and watcher.number(b) == second


def test_a_number_from_before_never_comes_back(tmp_path):
    """Otherwise a repository that changed while nobody listened would look unchanged."""
    source = Source()
    watcher = Watcher(source)
    root = str(tmp_path / "a")
    watcher.watch([root])
    seen = {watcher.number(root)}
    for _ in range(5):
        watcher.watch([])
        assert watcher.number(root) is None
        source.wanted = {}
        watcher.watch([root])
        assert watcher.number(root) not in seen
        seen.add(watcher.number(root))


def test_without_a_source_nothing_is_known(tmp_path, monkeypatch):
    monkeypatch.setattr("flowcodr.watcher._for_this_system", lambda: None)
    watcher = Watcher()
    watcher.watch([str(tmp_path)])
    assert watcher.number(tmp_path) is None
    watcher.close()


def test_lost_and_closed(tmp_path):
    source = Source()
    watcher = Watcher(source)
    root = str(tmp_path / "a")
    watcher.watch([root])
    watcher.lost(next(iter(source.wanted)))
    assert watcher.number(root) is None
    watcher.moved("nobody")
    watcher.close()
    watcher.close()
    assert source.closed


def test_there_is_a_limit(tmp_path):
    source = Source()
    Watcher(source).watch([f"{tmp_path}/r{i}" for i in range(MOST + 50)])
    assert len(source.wanted) == MOST


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows")
def test_windows_tells_about_every_folder(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        (root / "src" / "deep").mkdir(parents=True)
        (root / ".git" / "objects").mkdir(parents=True)
    watcher = Watcher()
    try:
        watcher.watch([str(a), str(b), r"\\nowhere.invalid\share"])

        def soon(wanted) -> bool:
            until = time.monotonic() + 10
            while time.monotonic() < until:
                if wanted():
                    return True
                time.sleep(0.02)
            return False

        assert soon(lambda: None not in (watcher.number(a), watcher.number(b)))
        assert watcher.number(r"\\nowhere.invalid\share") is None
        first, second = watcher.number(a), watcher.number(b)
        (a / "src" / "deep" / "hub.cpp").write_text("1")
        assert soon(lambda: watcher.number(a) != first)
        (b / ".git" / "objects" / "ab").write_text("1")
        time.sleep(0.3)
        assert watcher.number(b) == second
        # a repository can be renamed while it is watched
        b.rename(tmp_path / "c")
        watcher.watch([str(a)])
        assert soon(lambda: watcher.number(b) is None)
    finally:
        watcher.close()
