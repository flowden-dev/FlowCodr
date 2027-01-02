"""Everything that comes from outside and can be damaged, locked or made on purpose to confuse:
patches, archives, folders, settings and the programs of other companies."""

import json
import os
import sys
import zipfile
from pathlib import Path

import pytest
from test_binary import payload, varint

from flowcodr import sources, storage, toolchain
from flowcodr.binary import validate_binary
from flowcodr.hazards import find, in_patch
from flowcodr.patch import Patch, PatchError, header_paths, path_field, replace_block, unquote
from flowcodr.sources import changed_files, expand, read_patch_file, save_patch
from flowcodr.storage import HistoryEntry, Store, repository_lock
from flowcodr.toolchain import ToolError

HEAD = b"diff --git a/a.txt b/a.txt\n"
TEXT = HEAD + b"--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-one\n+two\n"


# names


@pytest.mark.parametrize(
    ("raw", "name"),
    [
        (rb'"a\tb\n\"\\"', 'a\tb\n"\\'),
        (rb'"\303\244.txt"', "ä.txt"),
        (b"plain name", "plain name"),
    ],
)
def test_names_as_git_quotes_them(raw, name):
    assert unquote(raw) == name


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b'"open', "Unterminated"),
        (b'"end\\"', "Incomplete"),
        (rb'"\777"', "Invalid filename escape"),
        (rb'"\q"', "Unsupported filename escape"),
        (rb'"\377"', "UTF-8"),
    ],
)
def test_names_that_are_not_quoted_by_git(raw, message):
    with pytest.raises(PatchError, match=message):
        unquote(raw)


def test_fields_with_names():
    assert path_field(b"/dev/null", 1) is None and path_field(b"a/src/x.c", 1) == "src/x.c"
    with pytest.raises(PatchError, match="too few"):
        path_field(b"x.c", 1)


@pytest.mark.parametrize(
    "line",
    [
        b"diff --git x y",
        b"diff --git a/../x b/../x",
        b'diff --git "a/x b/x',
        b"diff --git a/b b/c b/d",
    ],
)
def test_headers_that_say_nothing_certain(line):
    with pytest.raises(PatchError, match="Unsupported diff header"):
        header_paths(line)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (b"@@ -1,2 +1 @@\n-one\n@@ -5 +5 @@\n", "before its declared"),
        (b"@@ nonsense @@\n", "Invalid unified diff"),
        (b"@@ -1 +1 @@\nxone\n", "Invalid or truncated"),
        (b"@@ -1 +1,3 @@\n-one\n-two\n+x\n", "exceeds"),
        (b"@@ -1 +1 @@\n-one\n+two\n+three\n", "outside its declared"),
        (b"@@ -1,2 +1 @@\n-one\n+two", "before its declared"),
    ],
)
def test_pieces_whose_numbers_do_not_fit(body, message):
    """Git would take them or not, depending on its version, so nobody can review them."""
    with pytest.raises(PatchError, match=message):
        Patch.parse(HEAD + b"--- a/a.txt\n+++ b/a.txt\n" + body)


@pytest.mark.parametrize(
    ("head", "message"),
    [
        (b"--- a/b.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-one\n+two\n", "before path"),
        (b"--- a/a.txt\n+++ b/b.txt\n@@ -1 +1 @@\n-one\n+two\n", "after path"),
        (b"rename from b.txt\nrename to a.txt\n", "source path"),
        (b"copy from a.txt\ncopy to b.txt\n", "destination path"),
        (b"index 1..2 120000\n", "symlink"),
        (b"new file mode 120000\n", "special file modes"),
        (b"@@ -1 +1 @@\n-one\n+two\n", "Missing text diff headers"),
    ],
)
def test_headers_that_contradict_each_other(head, message):
    with pytest.raises(PatchError, match=message):
        Patch.parse(HEAD + head)


def test_what_a_patch_can_say_about_a_file():
    def one(head: bytes, body: bytes):
        return Patch.parse(head + body).files[0]

    added = one(HEAD, b"new file mode 100755\n--- /dev/null\n+++ b/a.txt\n@@ -0,0 +1 @@\n+x\n")
    assert (added.kind, added.old, added.new_mode) == ("Added", None, "100755")
    gone = one(HEAD, b"deleted file mode 100644\n--- a/a.txt\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n")
    assert (gone.kind, gone.new, gone.path) == ("Deleted", None, "a.txt")
    mode = one(HEAD, b"old mode 100644\nnew mode 100755\n")
    assert (mode.old_mode, mode.new_mode, mode.added) == ("100644", "100755", 0)
    copied = one(b"diff --git a/a.txt b/b.txt\n", b"copy from a.txt\ncopy to b.txt\n")
    assert copied.kind == "Copied" and copied.paths == ("a.txt", "b.txt")
    last = one(HEAD, TEXT[len(HEAD) :] + b"\\ No newline at end of file\n")
    assert (last.added, last.removed) == (1, 1)
    with pytest.raises(PatchError, match="explicit rename"):
        one(b"diff --git a/a.txt b/b.txt\n", b"--- a/a.txt\n+++ b/b.txt\n@@ -1 +1 @@\n-x\n+y\n")


def test_the_text_of_an_email_stays_around_a_changed_file():
    mail = b"From 1 Mon\nSubject: x\n\n---\n" + TEXT + b"-- \n2.40.0\n\n"
    fresh = replace_block(Patch.parse(mail), 0, TEXT.replace(b"two", b"2"))
    assert fresh.startswith(b"From 1 Mon") and fresh.endswith(b"-- \n2.40.0\n\n")
    assert b"+2\n" in fresh and b"two" not in fresh


def test_a_folder_in_the_place_of_a_file():
    data = TEXT + TEXT.replace(b"a.txt", b"a.txt/b.txt")
    with pytest.raises(PatchError, match="File/directory"):
        Patch.parse(data)


# binaries


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"literal 99999999999\n", "exceeds the 32 MiB"),
        (b"literal 3\n!abc\n\n", "framing"),
        (b"literal 3\nA" + b'"' * 5 + b"\n\n", "base85|framing|compressed"),
        (b"literal 3\nDabcde\n\n", "compressed|framing"),
        (b"", "one or two"),
        (payload(b"delta", b"\xff" * 11), "delta size"),
        (payload(b"delta", b""), "delta size"),
    ],
)
def test_damaged_binaries(raw, message):
    with pytest.raises(PatchError, match=message):
        validate_binary(raw)


def test_a_good_binary_has_its_size():
    assert validate_binary(payload(b"literal", b"x" * 300)) == 300
    assert validate_binary(payload(b"delta", varint(10) + varint(5000) + b"\x01")) == 5000


# files and folders with patches


def test_patch_files_that_cannot_be_read(tmp_path, monkeypatch):
    with pytest.raises(PatchError, match="no longer exists"):
        read_patch_file(tmp_path / "gone.patch")

    def refuse(error):
        def read(_):
            raise error

        return read

    for error, message in ((PermissionError(), "locked"), (IsADirectoryError(), "not a folder")):
        monkeypatch.setattr(sources.Patch, "read", refuse(error))
        with pytest.raises(PatchError, match=message):
            read_patch_file(tmp_path / "a.patch")


def test_a_folder_with_a_damaged_patch_keeps_the_others(tmp_path, monkeypatch):
    (tmp_path / "a.patch").write_bytes(TEXT)
    (tmp_path / "b.patch").write_bytes(b"nothing")
    found = expand(tmp_path)
    assert len(found.sources) == 1 and found.warnings[0].startswith("b.patch: Use a Git-format")
    assert found.sources[0].folder == tmp_path
    (tmp_path / "a.patch").write_bytes(b"nothing")
    with pytest.raises(PatchError, match="b.patch"):
        expand(tmp_path)
    monkeypatch.setattr(sources, "MAX_FOLDER_ENTRIES", 1)
    (tmp_path / "a.patch").write_bytes(TEXT)
    assert "Stopped looking" in expand(tmp_path).warnings[0]


def test_folders_that_nobody_may_read(tmp_path, monkeypatch):
    (tmp_path / "deep").mkdir()
    (tmp_path / "deep/a.patch").write_bytes(TEXT)
    (tmp_path / "locked").mkdir()
    scan = os.scandir

    def scandir(path):
        if Path(path).name in hidden:
            raise PermissionError(13, "Permission denied")
        return scan(path)

    hidden = {"locked"}
    monkeypatch.setattr(sources.os, "scandir", scandir)
    found = expand(tmp_path)
    assert len(found.sources) == 1 and "Permission denied" in found.warnings[0]
    hidden.add(tmp_path.name)
    with pytest.raises(PatchError, match="could not be read"):
        expand(tmp_path)


def bundle(path: Path, **members) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name.replace("__", "/").replace("_dot_", "."), data)
    return path


def test_archives_that_cannot_be_read(tmp_path, monkeypatch):
    with pytest.raises(PatchError, match="no longer exists"):
        expand(tmp_path / "gone.zip")
    place = bundle(tmp_path / "a.zip", a_dot_patch=TEXT, b_dot_patch=TEXT)
    monkeypatch.setattr(sources, "MAX_ARCHIVE_ENTRIES", 1)
    with pytest.raises(PatchError, match="more than 1 entries"):
        expand(place)
    monkeypatch.undo()
    monkeypatch.setattr(sources, "MAX_PATCH_BYTES", 10)
    with pytest.raises(PatchError, match="larger than"):
        expand(place)
    monkeypatch.undo()
    monkeypatch.setattr(sources, "MAX_ARCHIVE_BYTES", len(TEXT) + 5)
    found = expand(place)
    assert len(found.sources) == 1 and "Stopped reading" in found.warnings[0]
    monkeypatch.undo()

    def locked(*_):
        raise PermissionError

    monkeypatch.setattr(sources.zipfile, "ZipFile", locked)
    with pytest.raises(PatchError, match="locked"):
        expand(place)


def test_a_damaged_member_is_named(tmp_path):
    place = bundle(tmp_path / "a.zip", a_dot_patch=TEXT, b_dot_patch=TEXT.replace(b"two", b"six"))
    data = place.read_bytes()
    place.write_bytes(data.replace(b"+six", b"+SIX", 1))
    found = expand(place)
    assert len(found.sources) == 1 and "b.patch could not be read" in found.warnings[0]


def test_finished_files_of_a_bundle(tmp_path):
    """One repository has them directly, several have a folder for each."""
    folder = tmp_path / "bundle"
    for name, text in (("a.txt", b"two\n"), ("other/a.txt", b"2\n")):
        path = folder / "changed-files" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text)
    (folder / "a.patch").write_bytes(TEXT)
    (source,) = expand(folder).sources
    assert changed_files(source, "a.txt") == (b"two\n", b"2\n")
    assert changed_files(source, "b.txt") == ()
    place = bundle(
        tmp_path / "a.zip",
        **{
            "x__a_dot_patch": TEXT,
            "x__changed-files__a_dot_txt": b"two\n",
            "x__changed-files__other__a_dot_txt": b"2\n",
            "x__changed-files__deep__er__a_dot_txt": b"no",
        },
    )
    (source,) = expand(place).sources
    assert source.folder == tmp_path and changed_files(source, "a.txt") == (b"two\n", b"2\n")
    place.unlink()
    assert changed_files(source, "a.txt") == ()


def test_an_edited_patch_goes_back_into_its_bundle(tmp_path):
    place = bundle(
        tmp_path / "a.zip",
        a_dot_patch=TEXT,
        **{"changed-files__a_dot_txt": b"two\n", "__README_dot_html": b"<html>"},
    )
    (source,) = expand(place).sources
    fresh = TEXT.replace(b"two", b"2")
    assert save_patch(source, fresh, {"a.txt": b"2\n"}, tmp_path / "keep") == place
    with zipfile.ZipFile(place) as archive:
        assert archive.read("a.patch") == fresh and archive.read("changed-files/a.txt") == b"2\n"
        assert archive.read("/README.html") == b"<html>"
    (kept,) = (tmp_path / "keep").iterdir()
    assert kept.read_bytes() == TEXT, "the earlier patch is never lost"
    with pytest.raises(PatchError, match="changed in a.zip"):
        save_patch(source, fresh, {}, tmp_path / "keep")
    assert not list(tmp_path.glob(".*")), "nothing is left behind"


def test_a_patch_file_that_somebody_else_changed_is_not_overwritten(tmp_path):
    place = tmp_path / "a.patch"
    place.write_bytes(TEXT)
    source = read_patch_file(place)
    (tmp_path / "changed-files").mkdir()
    (tmp_path / "changed-files/a.txt").write_bytes(b"two\n")
    fresh = TEXT.replace(b"two", b"2")
    assert save_patch(source, fresh, {"a.txt": b"2\n"}, tmp_path / "keep") == place
    assert (tmp_path / "changed-files/a.txt").read_bytes() == b"2\n"
    with pytest.raises(PatchError, match="changed on disk"):
        save_patch(source, fresh, {}, tmp_path / "keep")
    pasted = sources.Source(source.patch, source.notes, "key", "Clipboard")
    with pytest.raises(PatchError, match="Use Save copy"):
        save_patch(pasted, fresh, {}, tmp_path / "keep")


def test_a_full_drive_leaves_the_bundle_alone(tmp_path, monkeypatch):
    place = bundle(tmp_path / "a.zip", a_dot_patch=TEXT)
    before = place.read_bytes()
    (source,) = expand(place).sources

    def full(*_):
        raise OSError("No space left on device")

    monkeypatch.setattr(sources.os, "replace", full)
    with pytest.raises(PatchError, match="could not be updated"):
        save_patch(source, TEXT.replace(b"two", b"2"), {}, tmp_path / "keep")
    assert place.read_bytes() == before and not list(tmp_path.glob(".*"))


# settings


def test_a_damaged_row_does_not_lose_the_history(tmp_path):
    store = Store(tmp_path)
    store.add_history(HistoryEntry(1.0, "a.patch", "/a", files=("x",)))
    store.add_history(HistoryEntry(2.0, "b.patch", "/a"))
    with store.connect() as db:
        db.execute("UPDATE history SET files='{' WHERE patch='a.patch'")
        db.execute("INSERT INTO remarks VALUES ('d', '{', 1.0)")
    assert [(e.patch, e.files) for e in store.history()] == [("b.patch", ()), ("a.patch", ())]
    assert store.remarks("d") == [] and store.remarks("unknown") == []


def test_settings_that_cannot_be_moved_are_reported(tmp_path, monkeypatch):
    legacy, fresh = tmp_path / "Old", tmp_path / "New"
    Store(legacy).set("theme", "light")
    monkeypatch.setattr(storage, "data_directory", lambda: fresh)
    monkeypatch.setattr(storage, "data_override", lambda: None)
    monkeypatch.setattr(storage, "legacy_directories", lambda: (legacy,))

    def refuse(*_):
        raise OSError("in use")

    monkeypatch.setattr(storage.os, "replace", refuse)
    store = Store()
    assert "could not be moved: in use" in store.migration_error and store.migrated is None
    assert store.get("theme") is None and not list(fresh.glob("*migrating*"))
    monkeypatch.undo()
    assert Store(legacy).get("theme") == "light", "the old settings are still there"


def test_two_windows_never_write_to_one_repository(tmp_path):
    with repository_lock(tmp_path, tmp_path / "repo"):
        with pytest.raises(PatchError, match="Another FlowCodr"):
            with repository_lock(tmp_path, tmp_path / "repo"):
                pass
        with repository_lock(tmp_path, tmp_path / "other"):
            pass
    with repository_lock(tmp_path, tmp_path / "repo"):
        pass


@pytest.mark.skipif(sys.platform != "win32", reason="needs the registry")
def test_the_repositories_of_the_first_version_are_taken_over_once(tmp_path, monkeypatch):
    import winreg

    values = {"RecentRepos": [str(tmp_path / "a"), "relative"], "GitExe": "C:/git.exe"}

    class Key:
        __enter__ = lambda self: self  # noqa: E731
        __exit__ = lambda self, *_: None  # noqa: E731

    monkeypatch.setattr(winreg, "OpenKey", lambda *_: Key())
    monkeypatch.setattr(winreg, "QueryValueEx", lambda _, name: (values[name], 1))
    store = Store(tmp_path / "data")
    assert store.import_legacy() == 2 and store.import_legacy() == 0
    assert store.get("git") == "C:/git.exe"


# programs of Microsoft


def program(folder: Path, name: str, answer: str) -> Path:
    """A program that says something, for a system without the real one."""
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\ncat <<'END'\n{answer}\nEND\n")
    path.chmod(0o755)
    return path


@pytest.mark.skipif(sys.platform == "win32", reason="a script stands for the program")
def test_an_msbuild_that_was_picked(tmp_path):
    place = program(tmp_path, "VS/MSBuild/Current/Bin/MSBuild.exe", "17.12.6.51805")
    studio = toolchain.from_program(place)
    assert (studio.name, studio.version) == ("MSBuild", "17.12.6.51805")
    assert studio.folder == tmp_path / "VS" and studio.msbuild == place
    with pytest.raises(ToolError, match="older than"):
        toolchain.from_program(program(tmp_path, "old/MSBuild.exe", "14.0.25420.1"))
    with pytest.raises(ToolError, match="older than"):
        toolchain.from_program(program(tmp_path, "odd/MSBuild.exe", "hello"))
    with pytest.raises(ToolError, match=r"Choose an MSBuild\.exe"):
        toolchain.from_program(tmp_path / "gone/MSBuild.exe")
    place.chmod(0o644)
    with pytest.raises(ToolError, match="does not start"):
        toolchain.from_program(place)


@pytest.mark.skipif(sys.platform == "win32", reason="a script stands for the program")
def test_the_installer_of_visual_studio(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(toolchain, "_program_folders", lambda: (tmp_path / "a", tmp_path / "b"))
    name = "Microsoft Visual Studio/Installer/vswhere.exe"
    assert toolchain._vswhere() == []
    program(tmp_path / "a", name, "not json")
    program(tmp_path / "b", name, json.dumps([{"installationPath": "C:/VS"}, "odd"]))
    assert toolchain._vswhere() == [{"installationPath": "C:/VS"}]
    assert "vswhere" in caplog.text


# tables that fill the memory


@pytest.mark.parametrize(
    ("code", "values"),
    [
        (
            "enum { kA, kCount = 100000, kLast };\nstruct E { int a = 1, b = 2, c = 3; };\n"
            "std::array<E, kCount> g_t{};",
            300_000,
        ),
        ("#define COUNT (1 << 20)\nstruct E { int a = 1; int b = 2; };\nE g_t[COUNT];", 2 << 20),
        (
            "struct In { float x = 1.0f; float y[16]; };\n"
            "struct Out { std::array<In, 64> a{}; In b[4][8]; };\nstd::array<Out, 4096> g{};",
            6_684_672,
        ),
        (
            "namespace a { struct E { int v = 0; }; }\nnamespace b { struct E { int v; }; }\n"
            "std::array<a::E, 2000000> g{};",
            2_000_000,
        ),
        ("struct E { int v; E() : v(3) {} };\nstd::array<E, 1000000> g{};", 1_000_000),
        ("struct E { int v = 1; };\nvoid f() { static std::array<E, 3000000> t{}; }", 3_000_000),
        ("int g_zero[100000000];", 0),
        ("struct E { int v = 1; };\nstd::vector<E> g(1000000);", 0),
        ("constexpr int kZ = 0;\nstruct E { int v = 1; };\nE g[5 / kZ];", 0),
        ("enum class Id { One, Two, Count };\nstruct E { int v = 1; };\nE g[(int)Id::Count];", 0),
        ("std::array<E, 10", 0),
        ("std::array<Unknown, 5> g{};", 0),
    ],
)
def test_tables_that_the_compiler_fills_one_by_one(code, values):
    found = [hazard.count for hazard in find("a.cpp", code)]
    assert found == ([values] if values else [])


def test_only_tables_of_the_patch_count(tmp_path):
    """The size often stands in a header that the patch does not touch."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src/sizes.h").write_text("constexpr int kMany = 3000000;\n")
    old = '#include "sizes.h"\n#include "gone.h"\nstruct E { int v = 1; };\nstd::array<E, kMany> g_old{};\n'
    new = old + "std::array<E, kMany> g_new{};\n"
    found = in_patch(tmp_path, {"src/a.cpp": old}, {"src/a.cpp": new, "b.py": "x"})
    assert [(h.line, h.count) for h in found] == [(5, 3_000_000)]
    assert in_patch(tmp_path, {}, {"b.py": "a[1]"}) == [] == in_patch(tmp_path, {}, {"b.cpp": "x"})
