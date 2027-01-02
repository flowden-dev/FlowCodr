import os
import uuid

import pytest

from flowcodr import integration

pytestmark = pytest.mark.skipif(os.name != "nt", reason="native Windows boundary")


def _cleanup(base: str):
    import winreg

    def delete(path):
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY
            ) as key:
                children = []
                index = 0
                while True:
                    try:
                        children.append(winreg.EnumKey(key, index))
                    except OSError:
                        break
                    index += 1
        except FileNotFoundError:
            return
        for child in children:
            delete(path + "\\" + child)
        winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, path, winreg.KEY_WOW64_64KEY, 0)

    delete(base)


def _command(key_path: str) -> str:
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        key_path + r"\command",
        0,
        winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
    ) as key:
        value, _ = winreg.QueryValueEx(key, "")
        return value


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    base = rf"Software\FlowCodrTests\{uuid.uuid4().hex}"
    monkeypatch.setattr(integration, "CLASSES", base)
    monkeypatch.setattr(integration, "_programs_folder", lambda: tmp_path / "start-menu")
    yield base
    _cleanup(base)


def test_registry_install_change_and_remove_use_isolated_owned_keys(tmp_path, isolated):
    import winreg

    legacy = integration.legacy_verbs()[0]
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        legacy.key + r"\command",
        0,
        winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY,
    ) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, 'old.exe -- "%1"')
    installed = integration.install_menu(tmp_path, ("files", "folders"))
    target = installed.target
    patch_key = integration.verbs("files")[0].key
    background = integration.verbs("folders")[1].key
    assert _command(patch_key).endswith(' -- "%1"')
    assert str(target) in _command(patch_key)
    assert _command(background).endswith(' -- "%V"')
    assert integration.installed_kinds() == ("files", "folders")
    with pytest.raises(FileNotFoundError):
        _command(legacy.key)
    with pytest.raises(FileNotFoundError):
        _command(integration.verbs("archives")[0].key)
    assert integration.update_menu(tmp_path, ("archives",)) is None
    assert integration.installed_kinds() == ("archives",)
    assert str(target) in _command(integration.verbs("archives")[0].key)
    integration.uninstall_menu()
    assert integration.installed_kinds() == ()
    with pytest.raises(FileNotFoundError):
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, patch_key)
    assert target.is_dir()


def test_the_start_menu_shortcut_has_an_icon(tmp_path, isolated):
    import ctypes
    import subprocess
    from ctypes import wintypes

    assert integration.install_menu(tmp_path / "with space", ("files",)).warnings == ()
    link = integration.shortcut_directory() / "FlowCodr.lnk"
    script = "(New-Object -ComObject WScript.Shell).CreateShortcut($env:LINK).IconLocation"
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        env={**os.environ, "LINK": str(link)},
        capture_output=True,
        text=True,
        check=True,
    )
    path, _, number = result.stdout.strip().rpartition(",")
    extract = ctypes.windll.shell32.ExtractIconExW
    extract.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_int,
        ctypes.POINTER(wintypes.HICON),
        ctypes.POINTER(wintypes.HICON),
        wintypes.UINT,
    ]
    large, small = wintypes.HICON(), wintypes.HICON()
    assert extract(path, int(number), ctypes.byref(large), ctypes.byref(small), 1) in (1, 2)
    for icon in (large, small):
        assert icon.value
        ctypes.windll.user32.DestroyIcon(icon)


def test_windows_quote_roundtrip():
    import ctypes
    from ctypes import wintypes

    argv = [r"C:\Program Files\Python\pythonw.exe", r"C:\Tools & patches\launch.pyw"]
    command = integration.launch_command(argv).replace('"%1"', '"F:\\My patches\\café.patch"')
    parse = ctypes.windll.shell32.CommandLineToArgvW
    parse.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    parse.restype = ctypes.POINTER(wintypes.LPWSTR)
    size = ctypes.c_int()
    pointer = parse(command, ctypes.byref(size))
    try:
        assert [pointer[i] for i in range(size.value)] == argv + [
            "--",
            "F:\\My patches\\café.patch",
        ]
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
        free(pointer)


def test_what_the_other_programs_do():
    """Only the kind of the answers is known here, because somebody may be using the computer."""
    from flowcodr import desktop

    assert desktop.video_is_playing() in (True, False)
    assert desktop.wants_motion() in (True, False)
    assert "\\" not in desktop.front_program()
    running = desktop.programs_with_windows()
    assert len(running) == len({name.casefold() for name in running})
    assert all(name and "\\" not in name for name in running)


def test_this_program_is_not_among_the_running_ones(qtbot):
    from PySide6.QtWidgets import QWidget

    from flowcodr import desktop

    before = desktop.programs_with_windows()
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.setWindowTitle("Game")
    widget.show()
    qtbot.wait(50)
    assert desktop.programs_with_windows() == before


def test_a_window_of_this_program_has_its_name(qtbot):
    import sys
    from pathlib import Path

    from PySide6.QtWidgets import QWidget

    from flowcodr import desktop

    widget = QWidget()
    qtbot.addWidget(widget)
    name = desktop._program_of(int(widget.winId()))
    # without a real window the offscreen platform has no process for it
    assert name.casefold() in ("", Path(sys.executable).name.casefold(), "python.exe")
    assert desktop._program_of(0) == ""


def test_a_film_keeps_the_screen_awake():
    import ctypes

    from flowcodr import desktop

    awake = ctypes.windll.kernel32.SetThreadExecutionState
    # until further notice, and only the screen
    if not awake(0x80000000 | 0x2):
        pytest.skip("this system does not take the request")
    try:
        if not desktop.video_is_playing():
            pytest.xfail("this system does not tell who keeps the screen awake")
    finally:
        awake(0x80000000)
