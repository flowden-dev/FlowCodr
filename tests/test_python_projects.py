"""Python projects: their steps, their environment, and what their tools print."""

import os
import sys
import venv
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import run

from flowcodr import pythonproject
from flowcodr.builder import PythonBuilder, builder_for, proposed
from flowcodr.buildmodel import Order, Setup
from flowcodr.engine import FileState
from flowcodr.git import Git
from flowcodr.pythonproject import LINT, PACKAGE, SYNTAX, TESTS

GOOD = "def double(n):\n    return n * 2\n"
BAD = "def double(n):\n    return n * 3\n"
CHECK = "from tool.core import double\n\n\ndef test_double():\n    assert double(2) == 4\n"


@pytest.fixture
def project(repo) -> Path:
    files = {
        "pyproject.toml": "[project]\nname = 'tool'\n[tool.pytest.ini_options]\n",
        "src/tool/__init__.py": "",
        "src/tool/core.py": GOOD,
        "tests/test_core.py": CHECK,
    }
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "python")
    return repo


@pytest.fixture
def environment(project) -> Path:
    """The packages of this Python, in an environment of the project."""
    folder = project / ".venv"
    venv.create(folder, with_pip=False, symlinks=os.name != "nt")
    python = pythonproject.interpreters(project)[0]
    site = next(iter([*folder.glob("Lib/site-packages"), *folder.glob("lib/*/site-packages")]))
    place = Path(pytest.__file__).parents[1]
    (site / "shared.pth").write_text(f"{place}\n")
    (site / "pytest").mkdir()
    for file in (place / "pytest").glob("*.py"):
        (site / "pytest" / file.name).write_bytes(file.read_bytes())
    return python


def order(project, tmp_path, *modes, **changes) -> Order:
    keys = tuple(mode.key for mode in modes)
    setup = changes.pop("setup", Setup("pyproject.toml", keys))
    usual = Order(
        project,
        project / "pyproject.toml",
        keys,
        setup,
        copies=tmp_path / "copies",
        logs=tmp_path / "logs",
    )
    return replace(usual, **changes)


def build(what: Order):
    builder = builder_for(what, Git())
    assert isinstance(builder, PythonBuilder)
    return builder.run()


def test_the_steps_come_from_the_project(project):
    assert proposed(project) == Setup("pyproject.toml", ("Tests|",))
    assert pythonproject.read(project / "pyproject.toml").modes == (TESTS, SYNTAX)
    (project / "ruff.toml").write_text("")
    (project / "scripts").mkdir()
    (project / "scripts/build.py").write_text("print('done')\n")
    modes = pythonproject.read(project / "pyproject.toml").modes
    assert modes == (TESTS, SYNTAX, LINT, PACKAGE)
    # a damaged file still has steps, and the first one reports it
    (project / "pyproject.toml").write_text("[tool\n")
    assert TESTS in pythonproject.read(project / "pyproject.toml").modes


def test_a_folder_without_python_has_no_steps(tmp_path):
    assert pythonproject.find(tmp_path) is None and proposed(tmp_path) == Setup()


def test_tests_pass_and_name_what_failed(project, environment, tmp_path):
    report = build(order(project, tmp_path, TESTS))
    assert report.ok, (report.problems, report.lines)
    assert report.summary == "Tests passed" and report.studio == str(environment)
    (project / "src/tool/core.py").write_text(BAD)
    report = build(order(project, tmp_path, TESTS))
    assert not report.ok and report.summary == "Tests failed: 1 error"
    (problem,) = report.problems
    assert problem.text.startswith("test_double: assert 6 == 4")
    assert Path(problem.path) == project / "tests/test_core.py" and problem.line == 5
    assert any("double(2)" in line for line in problem.details)


def test_a_patch_is_tested_in_the_copy(project, environment, tmp_path):
    """The environment is the real one, and the code comes from the copy."""
    patched = (FileState("src/tool/core.py", BAD.encode(), "100644"),)
    report = build(order(project, tmp_path, TESTS, test=True, patched=patched))
    assert not report.ok and report.errors == 1
    # paths lead to the real folder
    assert Path(report.problems[0].path) == project / "tests/test_core.py"
    assert (project / "src/tool/core.py").read_text() == GOOD
    assert build(order(project, tmp_path, TESTS, test=True)).ok


def test_the_syntax_needs_no_environment(project, tmp_path):
    assert build(order(project, tmp_path, SYNTAX)).ok
    (project / "src/tool/broken.py").write_text("def broken(:\n    pass\n")
    (project / ".hidden").mkdir()
    (project / ".hidden/no.py").write_text("(")
    report = build(order(project, tmp_path, SYNTAX))
    (problem,) = report.problems
    assert Path(problem.path) == project / "src/tool/broken.py" and problem.line == 1
    assert report.summary == "Syntax failed: 1 error"
    assert not list(project.rglob("__pycache__"))


def test_steps_stop_at_the_first_failure(project, environment, tmp_path):
    (project / "src/tool/broken.py").write_text("(")
    report = build(order(project, tmp_path, SYNTAX, TESTS))
    assert report.failed_mode == "Syntax" and not any("test session" in t for t in report.lines)


def test_a_missing_package_is_named(project, environment, tmp_path):
    (project / "ruff.toml").write_text("")
    report = build(order(project, tmp_path, LINT))
    assert "ruff is not installed in .venv" in report.problems[-1].text


def test_no_tests_are_a_problem_with_a_name(project, environment, tmp_path):
    (project / "tests/test_core.py").write_text("")
    report = build(order(project, tmp_path, TESTS))
    assert not report.ok and report.problems[-1].text == "No tests found."


def test_the_build_script_and_a_program_run(project, tmp_path):
    (project / "scripts").mkdir()
    (project / "scripts/build.py").write_text("print('building it')\nraise SystemExit(4)\n")
    report = build(order(project, tmp_path, PACKAGE))
    assert "building it" in report.lines and "ended with code 4" in report.problems[-1].text
    note = tmp_path / "note"
    after = f"\"{sys.executable}\" -c \"open(r'{note}','w')\""
    setup = Setup("pyproject.toml", ("Syntax|",), after=after)
    assert build(order(project, tmp_path, SYNTAX, setup=setup)).ok and note.exists()


def test_an_environment_for_tests_is_found(project, environment):
    (project / ".venv").rename(project / ".venv-test")
    (found,) = pythonproject.interpreters(project)
    assert found.parts[-3] == ".venv-test" and pythonproject.has_module(found, "pytest")


def test_a_chosen_python_has_to_exist(project, tmp_path):
    setup = Setup("pyproject.toml", ("Syntax|",), studio="nowhere")
    report = build(order(project, tmp_path, SYNTAX, setup=setup))
    assert "Python not found: nowhere" in report.problems[-1].text


def test_ruff_and_warnings_are_understood():
    reader = pythonproject.PythonReader()
    reader.mode = LINT
    reader.feed("src\\tool\\core.py:3:8: F401 [*] `os` imported but unused")
    reader.feed("src/tool/new.py:1:1: invalid-syntax: Expected an expression")
    reader.feed("Found 2 errors.")
    assert [(p.code, p.line, p.column) for p in reader.problems] == [("F401", 3, 8), ("", 1, 1)]
    assert reader.problems[0].text == "`os` imported but unused"
    reader.mode = SYNTAX
    reader.feed('a.py:2: warning: invalid escape sequence "\\d"')
    assert reader.warnings == 1 and reader.errors == 2
    reader.mode = TESTS
    reader.feed("tests/test_core.py ......      [ 42%]")
    assert reader.file == "tests/test_core.py  42%"


def test_the_environment_stays_out_of_the_copy(project, environment, tmp_path):
    (project / ".gitignore").write_text(".venv/\n*.dll\n")
    site = next(environment.parents[1].rglob("site-packages"))
    (site / "large.dll").write_bytes(b"x")
    (project / "needed.dll").write_bytes(b"x")
    assert build(order(project, tmp_path, SYNTAX, test=True)).ok
    copied = {file.name for file in (tmp_path / "copies").rglob("*.dll")}
    assert copied == {"needed.dll"}


def test_a_test_file_that_cannot_be_loaded_says_why(project, environment, tmp_path):
    (project / "src/tool/core.py").write_text("raise RuntimeError('broken')\n")
    report = build(order(project, tmp_path, TESTS))
    (problem,) = report.problems
    assert problem.text.endswith("RuntimeError: broken") and problem.name == "core.py"
