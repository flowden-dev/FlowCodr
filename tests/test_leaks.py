"""Secrets in new lines: what is found, what is left alone, and when the user is asked."""

import subprocess

import pytest
from conftest import run
from test_commit import applied, make_patch

from flowcodr.leaks import Added, added_lines, in_added, in_patch, masked
from flowcodr.patch import Patch
from flowcodr.protection import Protection

# put together here, so that no scanner takes this file for a leak
ALPHABET = "aB3dE5gH7jK9mN2pQ4rS6tU8vW1xY0zC"
GITHUB = "gh" + "p_" + (ALPHABET * 2)[:36]
AWS = "AK" + "IA" + "Q3EGRT5YUI7OPLKJ"
ANTHROPIC = "sk-" + "ant-api03-" + ALPHABET
BEGIN = "-----BEGIN RSA " + "PRIVATE KEY-----"
BODY = "MIIEowIBAAKCAQEA" + ALPHABET + "x7Kq"


def found(text: str, path="src/config.py", new=False):
    lines = tuple(enumerate(text.split("\n"), 1))
    return [(leak.kind, leak.line) for leak in in_added([Added(path, lines, new)])]


@pytest.mark.parametrize(
    "text, kind",
    [
        (f'TOKEN = "{GITHUB}"', "GitHub token"),
        (f"curl -H 'Authorization: Bearer {GITHUB}'", "GitHub token"),
        (f"key: {AWS}", "AWS access key"),
        (f"// {ANTHROPIC}", "Anthropic key"),
        ("AI" + "za" + "SyD3kL9mN2pQ4rS6tU8vW1xY0zCaB5gH7jK", "Google API key"),
        ("xox" + "b-123498761234-" + ALPHABET, "Slack token"),
        ("sk_" + "live_" + ALPHABET, "Stripe key"),
        ("mysql://root:" + "s3cr3tPw@db.internal:3306/game", "Password in a URL"),
        ('password = "' + 'Tr0ub4dor&3"', "Password"),
        ('const char* DB_PASSWORD = "' + 'k9!mQ2zz";', "Password"),
        ('config["ApiKey"] = "' + ALPHABET + '";', "Key"),
        ('<add key="ApiSecret" value="' + ALPHABET + '" />', "Key"),
        ('"client_secret": "' + ALPHABET + '"', "Key"),
        ('"Server=db;Database=game;Uid=root;Pwd=' + 'hG7tRe2;"', "Password"),
        ("CREATE USER app IDENTIFIED BY '" + "hG7tRe2q';", "Password"),
        (f"{BEGIN}\n{BODY}\n", "Private key"),
        (f'KEY = "{BEGIN}\\n{BODY}"', "Private key"),
    ],
)
def test_secrets_are_found(text, kind):
    assert found(text) == [(kind, 1)]


@pytest.mark.parametrize(
    "text",
    [
        'password = "changeme"',
        'password = "your-password-1"',
        'password = os.environ["DB_PASSWORD"]',
        'password = "${DB_PASSWORD}"',
        'label = "Enter your password 1"',
        'passwordField.placeholder = "Password123 here"',
        'PASSWORD_HASH = "5f4dcc3b5aa765d61d8327deb882cf99"',
        'publicKeyToken="b77a5c561934e089"',
        'token = "identifier"',
        'std::string token = "end_of_file";',
        'api_key_url = "https://example.com/keys/1"',
        'secret_path = "C:\\\\keys\\\\one1"',
        "postgres://user:password@localhost/db".replace("password", "<password>"),
        "https://github.com/flowden-dev/FlowCodr",
        "commit 03b66e7a9b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e",
        '"integrity": "sha512-' + ALPHABET * 2 + '=="',
        "AK" + "IAIOSFODNN7EXAMPLE",
        "gh" + "p_" + "x" * 36,
        f'if line.startswith("{BEGIN}"):\n    return True',
        "void SetPassword(const std::string& password);",
        'password = password_from_user("Login2")',
        "DWORD key = 0x1F2E3D4C;",
    ],
)
def test_ordinary_code_is_left_alone(text):
    assert found(text) == []


def test_plain_values_count_in_settings_files_only():
    line = "DB_PASSWORD=" + "k9!mQ2zz"
    assert found(line, "deploy/app.ini") == [("Password", 1)]
    assert found(line, "main.cpp") == []
    assert found("password: " + "k9!mQ2zz  # local", "config.yml") == [("Password", 1)]
    assert found("password: ${{ secrets.DB }}", "ci.yml") == []


def test_files_that_are_secrets_themselves():
    assert found("", "certs/release.pfx", True) == [("Key file", 0)]
    assert found("", "certs/release.pfx") == []
    assert found("MODE=1", ".env", True) == [("Environment file", 0)]
    assert found("MODE=1", ".env.example", True) == []
    assert found("MODE=", ".env", True) == []


def test_binary_files_are_searched_for_known_formats():
    content = b"\0\1\2" * 5000 + GITHUB.encode() + b"\0" * 50
    leak = in_added([Added("sg.dll", binary=content)])[0]
    assert (leak.kind, leak.line) == ("GitHub token", 0)


def test_a_secret_is_never_kept_or_shown():
    leak = in_added([Added("a.py", ((1, GITHUB),))])[0]
    assert GITHUB not in repr(leak) and GITHUB[4:-4] not in repr(leak)
    assert masked("short1!") == "s…"
    assert in_added([Added("a.py", ((1, GITHUB),))], {leak.mark}) == ()


def test_diff_lines_have_the_number_of_the_new_file(repo):
    (repo / "hello.cpp").write_text("int main() {\n    return 2;\n}\n// one\n--- two\n++ three\n")
    (repo / "ünusual näme.txt").write_text("text\n")
    run(repo, "add", "-N", ".")
    diff = run(repo, "-c", "core.quotePath=true", "diff", "-U0")
    files = {added.path: added for added in added_lines(diff)}
    assert files["hello.cpp"].lines == (
        (2, "    return 2;"),
        (4, "// one"),
        (5, "--- two"),
        (6, "++ three"),
    )
    assert files["ünusual näme.txt"].new and files["ünusual näme.txt"].lines == ((1, "text"),)


def test_removed_and_unchanged_secrets_do_not_count(repo):
    (repo / "old.py").write_text(f'KEEP = "{GITHUB}"\nGONE = "{ANTHROPIC}"\nx = 1\n')
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "old")
    (repo / "old.py").write_text(f'KEEP = "{GITHUB}"\nx = 2\n')
    raw = run(repo, "diff", "--binary")
    assert in_patch(Patch.parse(raw)) == ()
    assert in_added(added_lines(run(repo, "diff", "-U0"))) == ()


def test_commit_and_push_are_searched_with_their_history(engine, repo, tmp_path):
    server = tmp_path / "server.git"
    subprocess.run(["git", "init", "-q", "--bare", str(server)], check=True)
    run(repo, "remote", "add", "origin", str(server))
    run(repo, "push", "-qu", "origin", "HEAD")
    run(repo, "config", "diff.noprefix", "true")
    branch = run(repo, "branch", "--show-current").decode().strip()

    def change():
        (repo / "hello.cpp").write_text(f'auto key = "{GITHUB}";\n')
        (repo / "new.py").write_text(f'a = 1\nkey = "{ANTHROPIC}"\n')

    run(repo, "config", "--unset", "diff.noprefix")
    raw = make_patch(repo, change)
    run(repo, "config", "diff.noprefix", "true")
    review = applied(engine, repo, raw)
    plan = engine.commit_plan(review)
    leaks = engine.leaks_in_commit(plan, f"Add it\n\n{AWS}")
    assert {(leak.path, leak.line) for leak in leaks} == {
        ("hello.cpp", 1),
        ("new.py", 2),
        ("commit message", 3),
    }
    engine.commit(review, "Add keys", plan)
    # removed again, but the first commit still has them
    run(repo, "rm", "-q", "new.py")
    (repo / "hello.cpp").write_text("int main() {}\n")
    run(repo, "commit", "-qam", f"Remove keys such as {AWS}")
    head, leaks = engine.leaks_in_push(repo, branch)
    assert head == run(repo, "rev-parse", "HEAD").decode().strip()
    assert {leak.path for leak in leaks} == {"hello.cpp", "new.py", "commit message"}
    assert all(leak.commit for leak in leaks)
    marks = {leak.mark for leak in leaks}
    assert engine.leaks_in_push(repo, branch, Protection(ignored=frozenset(marks)))[1] == ()
    run(repo, "push", "-q")
    assert engine.leaks_in_push(repo, branch)[1] == ()


def test_a_merge_only_counts_its_own_lines(engine, repo, tmp_path):
    server = tmp_path / "server.git"
    subprocess.run(["git", "init", "-q", "--bare", str(server)], check=True)
    run(repo, "remote", "add", "origin", str(server))
    branch = run(repo, "branch", "--show-current").decode().strip()
    run(repo, "push", "-qu", "origin", "HEAD")
    run(repo, "checkout", "-qb", "side")
    (repo / "hello.cpp").write_text("side\n")
    run(repo, "commit", "-qam", "side")
    run(repo, "checkout", "-q", branch)
    (repo / "hello.cpp").write_text("main\n")
    run(repo, "commit", "-qam", "main")
    subprocess.run(["git", "-C", str(repo), "merge", "-q", "side"], capture_output=True)
    (repo / "hello.cpp").write_text(f"main\nside\n{GITHUB}\n")
    run(repo, "commit", "-qam", "merge")
    leaks = engine.leaks_in_push(repo, branch)[1]
    assert [(leak.path, leak.line) for leak in leaks] == [("hello.cpp", 3)]


def test_push_stops_when_the_checked_commit_is_not_the_last(engine, repo, tmp_path):
    from flowcodr.engine import CommitError

    server = tmp_path / "server.git"
    subprocess.run(["git", "init", "-q", "--bare", str(server)], check=True)
    run(repo, "remote", "add", "origin", str(server))
    run(repo, "push", "-qu", "origin", "HEAD")
    branch = run(repo, "branch", "--show-current").decode().strip()
    head, _ = engine.leaks_in_push(repo, branch)
    run(repo, "commit", "-q", "--allow-empty", "-m", "another")
    with pytest.raises(CommitError, match="New commits"):
        engine.push(repo, branch, head)


def test_a_large_patch_is_searched_quickly():
    import time

    line = 'static const int values_of_table[] = { 0x1234, 0x5678, "password", token };'
    lines = tuple((i, line) for i in range(60000))
    start = time.monotonic()
    assert in_added([Added("table.cpp", lines)]) == ()
    assert time.monotonic() - start < 10
