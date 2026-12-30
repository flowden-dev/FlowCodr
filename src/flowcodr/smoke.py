"""Disposable fixture for exercising a packaged app without touching user data."""

from pathlib import Path

from .git import Git


def check_pictures():
    """The parts that read pictures come with files of their own, which a package can lack."""
    import io

    from PIL import Image

    from .pictures import load

    image = Image.new("RGB", (8, 8), "#3fdcf5")
    for form in ("PNG", "DDS", "PDF"):
        stream = io.BytesIO()
        image.save(stream, form)
        load(stream.getvalue(), f"sample.{form.lower()}")


def fixture(folder: Path) -> tuple[Path, Path]:
    repo = folder / "sample-repository"
    repo.mkdir()
    git = Git()
    git.run(repo, "init", "-q").require()
    git.run(repo, "config", "commit.gpgSign", "false").require()
    git.run(repo, "config", "core.autocrlf", "false").require()
    hooks = folder / "empty-hooks"
    hooks.mkdir()
    git.run(repo, "config", "core.hooksPath", str(hooks)).require()
    git.run(repo, "config", "user.name", "Package test").require()
    git.run(repo, "config", "user.email", "test@example.invalid").require()
    (repo / "sample.cpp").write_bytes(b"int main() {\n    return 1;\n}\n")
    git.run(repo, "add", ".").require()
    git.run(repo, "commit", "-qm", "test fixture").require()
    patch = folder / "test.patch"
    patch.write_bytes(
        b"diff --git a/sample.cpp b/sample.cpp\n--- a/sample.cpp\n+++ b/sample.cpp\n@@ -1,3 +1,3 @@\n int main() {\n-    return 1;\n+    return 2;\n }\n"
    )
    return repo, patch
