"""Finds Visual Studio and its Build Tools, version 2017 and newer."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .patch import PatchError

OLDEST = 15
YEARS = {15: "2017", 16: "2019", 17: "2022", 18: "2026"}
WORKLOAD = "Desktop development with C++"


class ToolError(PatchError):
    """Visual Studio or a part of it is missing."""


@dataclass(frozen=True)
class Studio:
    name: str
    version: str
    folder: Path
    msbuild: Path
    toolsets: frozenset[str] = frozenset()

    @property
    def major(self) -> int:
        head = self.version.split(".", 1)[0]
        return int(head) if head.isdigit() else 0

    @property
    def newest_toolset(self) -> str:
        found = [t for t in self.toolsets if re.fullmatch(r"v\d+", t)]
        return max(found, key=lambda t: int(t[1:]), default="")

    def lacks(self, toolsets) -> list[str]:
        """The toolsets that are not installed here. Unknown contents count as complete."""
        if not self.toolsets:
            return []
        have = {t.casefold() for t in self.toolsets}
        return sorted(t for t in toolsets if t and t.casefold() not in have)


def _numbers(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version)[:4])


def _program_folders() -> list[Path]:
    names = ("ProgramFiles(x86)", "ProgramFiles", "ProgramW6432")
    return [Path(v) for v in dict.fromkeys(os.environ.get(name) for name in names) if v]


def _vswhere() -> list[dict]:
    """What the Visual Studio Installer knows, including Build Tools and previews."""
    for folder in _program_folders():
        program = folder / "Microsoft Visual Studio/Installer/vswhere.exe"
        if not program.is_file():
            continue
        try:
            result = subprocess.run(
                [str(program), "-all", "-prerelease", "-products", "*", "-format", "json", "-utf8"],
                capture_output=True,
                timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
            found = json.loads(result.stdout.decode("utf-8", "replace") or "[]")
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            logging.getLogger("flowcodr").warning("vswhere: %s", exc)
            continue
        if isinstance(found, list) and found:
            return [entry for entry in found if isinstance(entry, dict)]
    return []


def msbuild_in(folder: Path) -> Path | None:
    """The 64-bit program first, because it can use more than 4 GB itself."""
    for part in ("MSBuild/Current/Bin", "MSBuild/15.0/Bin"):
        for program in ("amd64/MSBuild.exe", "MSBuild.exe"):
            if (folder / part / program).is_file():
                return folder / part / program
    return None


def toolsets_in(folder: Path) -> frozenset[str]:
    """The C++ toolsets of an installation, such as v143."""
    patterns = (
        "MSBuild/Microsoft/VC/v*/Platforms/*/PlatformToolsets/*",
        "Common7/IDE/VC/VCTargets/Platforms/*/PlatformToolsets/*",
    )
    return frozenset(
        path.name for pattern in patterns for path in folder.glob(pattern) if path.is_dir()
    )


def _title(entry: dict, version: str) -> str:
    name = str(entry.get("displayName") or "").strip()
    major = _numbers(version)[:1]
    if not name:
        name = f"Visual Studio {YEARS.get(major[0] if major else 0, version)}"
    preview = entry.get("isPrerelease") and not re.search("preview|insiders", name, re.I)
    return f"{name} Preview" if preview else name


def installed() -> tuple[Studio, ...]:
    """Every usable installation, the newest first."""
    found: dict[str, Studio] = {}
    for entry in _vswhere():
        folder = Path(str(entry.get("installationPath") or ""))
        version = str(entry.get("installationVersion") or "")
        if not folder.is_absolute() or _numbers(version)[:1] < (OLDEST,):
            continue
        msbuild = msbuild_in(folder)
        if msbuild is not None:
            studio = Studio(_title(entry, version), version, folder, msbuild, toolsets_in(folder))
            found.setdefault(os.path.normcase(str(folder)), studio)
    # an installation the installer lost track of still builds
    for base in _program_folders():
        for major, year in YEARS.items():
            for folder in sorted((base / "Microsoft Visual Studio").glob(f"{year}/*")):
                key = os.path.normcase(str(folder))
                msbuild = msbuild_in(folder) if key not in found else None
                if msbuild is not None:
                    name = f"Visual Studio {year} {folder.name}"
                    found[key] = Studio(name, f"{major}.0", folder, msbuild, toolsets_in(folder))
    order = sorted(found.values(), key=lambda s: (_numbers(s.version), s.name), reverse=True)
    # with the same version the full product goes before the Build Tools
    return tuple(sorted(order, key=lambda s: (-s.major, "build tools" in s.name.casefold())))


def from_program(program: str | Path) -> Studio:
    """An MSBuild.exe the user picked."""
    path = Path(program)
    if path.name.casefold() not in ("msbuild.exe", "msbuild") or not path.is_file():
        raise ToolError("Choose an MSBuild.exe.")
    folder = next((p for p in path.parents if (p / "MSBuild").is_dir()), path.parent)
    try:
        result = subprocess.run(
            [str(path), "-version", "-nologo"],
            capture_output=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        version = re.search(rb"(\d+)\.\d+[\d.]*", result.stdout)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ToolError(f"This MSBuild does not start: {exc}") from exc
    if version is None or int(version[1]) < OLDEST:
        raise ToolError("This MSBuild is older than Visual Studio 2017.")
    return Studio("MSBuild", version[0].decode(), folder, path, toolsets_in(folder))


def choose(
    studios: tuple[Studio, ...], toolsets=(), major: int = 0, wanted: str = ""
) -> tuple[Studio, str]:
    """The installation for a solution, and what is missing in it.

    `wanted` is the folder the user picked. Otherwise it is the version the solution was made
    with, as long as it has the toolsets, and then the newest one that has them."""
    if not studios:
        raise ToolError(
            f"No Visual Studio found. Install Visual Studio 2017 or newer with {WORKLOAD}."
        )
    if wanted:
        key = os.path.normcase(wanted)
        for studio in studios:
            if key in (os.path.normcase(str(studio.folder)), os.path.normcase(str(studio.msbuild))):
                return studio, _missing(studio, toolsets)
        raise ToolError(f"The chosen Visual Studio is not installed any more: {wanted}")
    complete = [studio for studio in studios if not studio.lacks(toolsets)]
    for group in (complete, list(studios)):
        for studio in group:
            if studio.major == major:
                return studio, _missing(studio, toolsets)
        if group:
            return group[0], _missing(group[0], toolsets)
    raise AssertionError("unreachable")


def _missing(studio: Studio, toolsets) -> str:
    missing = studio.lacks(toolsets)
    if not missing:
        return ""
    noun = "Toolset" if len(missing) == 1 else "Toolsets"
    return f"{noun} {', '.join(missing)} missing in {studio.name}"
