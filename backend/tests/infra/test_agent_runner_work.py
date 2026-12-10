"""`infra/agent_runner.py clone`, `install` and `session`, the prompt, and the paths a commit may not
touch, through the stand-ins `test_agent_runner.py` describes.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.infra.agent_runner_support import (
    FIX_TOOLS,
    PY,
    SHA,
    SLEEPER,
    agent_api,
    agent_fix,
    agent_issue,
    agent_runner,
    git,
    home_fixture,
    machine_fixture,
    run,
    step_seconds,
    units_seconds,
)
from tests.infra.support import (
    LocalMachine,
)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return home_fixture(tmp_path)


@pytest.fixture
def machine(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[LocalMachine]:
    yield from machine_fixture(home, tmp_path, monkeypatch)


KEY = "sk-ant-api03-" + "k" * 40


# --- clone, install and deliver -------------------------------------------------------------------


FAKE_GIT = """
import json, pathlib, sys
with open({log!r}, "a") as log:
    log.write(json.dumps(["git", *sys.argv[1:]]) + "\\n")
if "rev-parse" in sys.argv:
    print({head!r})
if "merge-base" in sys.argv:
    if "--is-ancestor" in sys.argv:
        sys.exit({ancestor!r})
    print({base!r})
"""
# The commit of `main` the run's work grew from, in the tests of a second run.
BASE = "b" * 40


def fake_git(
    machine: LocalMachine, tmp_path: Path, head: str = SHA, base: str = SHA, ancestor: int = 0
) -> Path:
    log = tmp_path / "tools.log"
    script = tmp_path / "fake_git.py"
    script.write_text(FAKE_GIT.format(log=str(log), head=head, base=base, ancestor=ancestor))
    machine.programs[agent_runner.GIT] = [PY, str(script)]
    return log


def test_the_agent_clones_the_public_repository_on_the_open_network_with_no_token(
    machine: LocalMachine,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # A second run: the branch's head is `SHA`, and it grew from `BASE` on `main`.
    fake_git(machine, tmp_path, head=BASE, base=BASE)
    status, printed = run(monkeypatch, capsys, ["clone"], SHA=SHA, GH_REPO="example/site")
    assert status == 0, printed
    assert BASE in printed
    work = f"{home}/work"
    hooks = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]
    assert [each.argv for each in machine.units] == [
        [
            "/usr/bin/git",
            "clone",
            "--quiet",
            "--no-checkout",
            "--no-tags",
            "--single-branch",
            "--branch",
            "main",
            "https://github.com/example/site.git",
            work,
        ],
        ["/usr/bin/git", "-C", work, *hooks, "fetch", "--quiet", "--no-tags", "origin", SHA],
        ["/usr/bin/git", "-C", work, *hooks, "merge-base", "origin/main", SHA],
        ["/usr/bin/git", "-C", work, *hooks, "checkout", "--quiet", "--detach", BASE],
        ["/usr/bin/git", "-C", work, *hooks, "config", "user.name", "github-actions[bot]"],
        [
            "/usr/bin/git",
            "-C",
            work,
            *hooks,
            "config",
            "user.email",
            "41898282+github-actions[bot]@users.noreply.github.com",
        ],
        ["/usr/bin/git", "-C", work, *hooks, "rev-parse", "HEAD"],
    ]
    clone, fetch, *rest = machine.units
    assert units_seconds(machine) + 60 <= step_seconds("clone")
    for each in (clone, fetch):
        assert "RuntimeMaxSec=180" in each.properties
        assert set(agent_runner.NETWORK["open"]) <= set(each.properties)
    for each in rest:
        assert set(agent_runner.NETWORK["closed"]) <= set(each.properties)
    for each in machine.units:
        assert not any("TOKEN" in name for name in each.env)


def test_a_clone_at_another_commit_fails(
    machine: LocalMachine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_git(machine, tmp_path, head="##[error]a line of the agent's " + "f" * 40, base=BASE)
    status, printed = run(monkeypatch, capsys, ["clone"], SHA=SHA, GH_REPO="example/site")
    assert status == 1
    assert f"isn't at {BASE}" in printed
    assert "a line of the agent's" not in printed


def test_a_clone_fails_when_where_the_work_left_main_isnt_a_commit(
    machine: LocalMachine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    log = fake_git(machine, tmp_path, base="##[error]a line of git's")
    status, printed = run(monkeypatch, capsys, ["clone"], SHA=SHA, GH_REPO="example/site")
    assert status == 1
    assert "main" in printed
    assert "a line of git's" not in printed
    assert not any("checkout" in json.loads(line) for line in log.read_text().splitlines())


FAKE_TOOL = """
import json, os, sys
with open({log!r}, "a") as log:
    log.write(json.dumps([{name!r}, *sys.argv[1:], os.getcwd()]) + "\\n")
print("::warning::from the install")
sys.exit(int({status!r}.get(" ".join(sys.argv[1:]), 0)))
"""


def fake_tools(machine: LocalMachine, tmp_path: Path, status: dict[str, int]) -> Path:
    """Stand-ins for uv and pnpm, which write what they were asked to the log `fake_git` writes to too."""
    log = tmp_path / "tools.log"
    for name, path in (("uv", agent_runner.UV), ("pnpm", agent_runner.PNPM)):
        script = tmp_path / f"fake_{name}.py"
        script.write_text(FAKE_TOOL.format(log=str(log), name=name, status=status))
        machine.programs[path] = [PY, str(script)]
    return log


def test_the_installs_run_as_the_agent_on_the_open_network_and_pyrights_download_comes_first(
    machine: LocalMachine,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (home / "work" / "backend").mkdir(parents=True)
    (home / "work" / "frontend").mkdir()
    fake_git(machine, tmp_path)
    log = fake_tools(machine, tmp_path, {"run pyright --version": 2})
    status, printed = run(monkeypatch, capsys, ["install"], SHA=SHA)
    assert status == 0, printed
    work = f"{home}/work"
    hooks = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]
    # The clone is shown to be at a commit of `main`'s before anything is installed, and put on the
    # run's own commit only once everything is.
    assert [json.loads(line) for line in log.read_text().splitlines()] == [
        ["git", "-C", work, *hooks, "merge-base", "--is-ancestor", "HEAD", "origin/main"],
        ["git", "-C", work, *hooks, "diff", "--name-only", "-z", "--no-renames", "HEAD", SHA, "--", *INPUTS],
        ["uv", "sync", "--locked", f"{work}/backend"],
        ["pnpm", "install", "--frozen-lockfile", f"{work}/frontend"],
        ["uv", "run", "pyright", "--version", f"{work}/backend"],
        ["git", "-C", work, *hooks, "checkout", "--quiet", "-b", "agent-fix", SHA],
        ["git", "-C", work, *hooks, "rev-parse", "HEAD"],
    ]
    for each in machine.units:
        if each.argv[0] == agent_runner.GIT:
            assert set(agent_runner.NETWORK["closed"]) <= set(each.properties)
        else:
            assert set(agent_runner.NETWORK["open"]) <= set(each.properties)
            assert "RuntimeMaxSec=240" in each.properties
    assert units_seconds(machine) + 60 <= step_seconds("install")
    assert "pyright" in printed
    assert "2" in printed


def test_nothing_is_installed_when_the_clone_isnt_at_a_commit_of_mains(
    machine: LocalMachine,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An install runs the tree's own code on the open network, so the tree must be `main`'s."""
    (home / "work" / "backend").mkdir(parents=True)
    fake_git(machine, tmp_path, ancestor=1)
    log = fake_tools(machine, tmp_path, {})
    status, printed = run(monkeypatch, capsys, ["install"], SHA=SHA)
    assert status == 1
    assert "isn't at a commit of main's" in printed
    assert [json.loads(line)[0] for line in log.read_text().splitlines()] == ["git"]


def test_an_install_fails_when_the_clone_doesnt_end_at_the_runs_commit(
    machine: LocalMachine,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (home / "work" / "backend").mkdir(parents=True)
    (home / "work" / "frontend").mkdir()
    fake_git(machine, tmp_path, head=BASE)
    fake_tools(machine, tmp_path, {})
    status, printed = run(monkeypatch, capsys, ["install"], SHA=SHA)
    assert status == 1
    assert f"isn't at {SHA}" in printed


# What the installs read, wherever in the tree, as git's pathspecs.
INPUTS = [
    ":(glob)**/package.json",
    ":(glob)**/pnpm-lock.yaml",
    ":(glob)**/pnpm-workspace.yaml",
    ":(glob)**/.npmrc",
    ":(glob)**/.pnpmfile.cjs",
    ":(glob)**/pyproject.toml",
    ":(glob)**/uv.lock",
    ":(glob)**/uv.toml",
    ":(glob)**/.python-version",
]


RECORDING_TOOL = """
import pathlib, sys
with open({log!r}, "a") as log:
    log.write(pathlib.Path("marker.txt").read_text())
"""


def later_run_origin(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str, str]:
    """A repository whose `main` has the installs' two folders, each with a `marker.txt`, and a branch
    `claude/issue-7` one commit on that writes `files`. Gives it, the commit the branch left `main` at
    and the branch's head, and leaves it on `main`."""
    origin = tmp_path / "origin"
    git(tmp_path, "init", "-q", "-b", "main", str(origin))
    for folder in ("backend", "frontend"):
        (origin / folder).mkdir()
        (origin / folder / "marker.txt").write_text("main's\n")
    git(origin, "add", ".")
    git(origin, "commit", "-q", "-m", "Start")
    base = git(origin, "rev-parse", "HEAD")
    git(origin, "checkout", "-q", "-b", "claude/issue-7")
    for path, text in files.items():
        (origin / path).parent.mkdir(parents=True, exist_ok=True)
        (origin / path).write_text(text)
    git(origin, "add", ".")
    git(origin, "commit", "-q", "-m", "An earlier run's work")
    sha = git(origin, "rev-parse", "HEAD")
    git(origin, "checkout", "-q", "main")
    return origin, base, sha


def record_installs(machine: LocalMachine, tmp_path: Path) -> Path:
    """Put a stand-in where uv and pnpm are that notes the `marker.txt` it finds itself beside. Gives
    the file it notes them in."""
    log = tmp_path / "seen.log"
    script = tmp_path / "recording_tool.py"
    script.write_text(RECORDING_TOOL.format(log=str(log)))
    for path in (agent_runner.UV, agent_runner.PNPM):
        machine.programs[path] = [PY, str(script)]
    return log


def test_a_second_runs_installs_see_mains_tree_and_the_session_gets_the_branchs(
    machine: LocalMachine,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """With real git: the branch of an earlier run changed a file in each folder the installs run in,
    though none of `INSTALL_INPUTS`. The installs run where `main` was when the branch left it, and only
    then is the clone put on the branch."""
    earlier = "an earlier run's\n"
    origin, base, sha = later_run_origin(
        tmp_path, {"backend/marker.txt": earlier, "frontend/marker.txt": earlier}
    )
    # Another issue's branch, and a tag, which the agent's clone mustn't hold: work built on either
    # would carry commits nobody read for this issue.
    git(origin, "checkout", "-q", "-b", "claude/issue-8", base)
    (origin / "others.txt").write_text("another issue's\n")
    git(origin, "add", "others.txt")
    git(origin, "commit", "-q", "-m", "Another issue's work")
    others = git(origin, "rev-parse", "HEAD")
    git(origin, "tag", "a-tag")
    git(origin, "checkout", "-q", "main")
    (origin / "later.txt").write_text("main moved on\n")
    git(origin, "add", "later.txt")
    git(origin, "commit", "-q", "-m", "Later")
    # By its address, as GitHub's is: git copies every object of a remote named by a path.
    monkeypatch.setattr(agent_runner, "github_remote", lambda repo: origin.as_uri())
    log = record_installs(machine, tmp_path)

    status, printed = run(monkeypatch, capsys, ["clone"], SHA=sha, GH_REPO="example/site")
    assert status == 0, printed
    work = home / "work"
    assert git(work, "rev-parse", "HEAD") == base
    refs = git(work, "for-each-ref", "--format=%(refname)").split()
    assert set(refs) - {"refs/remotes/origin/HEAD"} == {"refs/heads/main", "refs/remotes/origin/main"}
    absent = subprocess.run(
        ["git", "-C", str(work), "cat-file", "-e", f"{others}^{{commit}}"], capture_output=True, check=False
    )
    assert absent.returncode != 0, "another issue's work reached the agent's clone"
    status, printed = run(monkeypatch, capsys, ["install"], SHA=sha)
    assert status == 0, printed
    assert log.read_text() == "main's\n" * 3
    assert git(work, "rev-parse", "HEAD") == sha
    assert git(work, "rev-parse", "--abbrev-ref", "HEAD") == "agent-fix"
    assert (work / "backend" / "marker.txt").read_text() == "an earlier run's\n"
    assert git(work, "status", "--porcelain") == ""


@pytest.mark.parametrize(
    ("paths", "named"),
    [
        pytest.param(
            [
                "backend/pyproject.toml",
                "backend/uv.lock",
                "backend/uv.toml",
                "backend/.python-version",
                "frontend/package.json",
                "frontend/pnpm-lock.yaml",
                "frontend/.npmrc",
                "frontend/.pnpmfile.cjs",
                "pnpm-workspace.yaml",
            ],
            ".npmrc, .pnpmfile.cjs, .python-version, package.json, pnpm-lock.yaml, pnpm-workspace.yaml, "
            "pyproject.toml, uv.lock and uv.toml",
            id="each of them",
        ),
        pytest.param(["backend/tools/made/pyproject.toml"], "pyproject.toml", id="one, deep in the tree"),
    ],
)
def test_a_later_run_whose_branch_changed_what_the_installs_read_installs_nothing_and_says_why(
    machine: LocalMachine,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    paths: list[str],
    named: str,
) -> None:
    """With real git. The installs run in `main`'s tree, so the session's packages would be `main`'s
    and not the ones the branch asks for, and `uv run` can't put that right on the closed network."""
    origin, base, sha = later_run_origin(tmp_path, dict.fromkeys(paths, "an earlier run's\n"))
    monkeypatch.setattr(agent_runner, "github_remote", lambda repo: origin.as_uri())
    log = record_installs(machine, tmp_path)

    status, printed = run(monkeypatch, capsys, ["clone"], SHA=sha, GH_REPO="example/site")
    assert status == 0, printed
    status, printed = run(monkeypatch, capsys, ["install"], SHA=sha)
    assert status == 1
    assert f"The branch changed {named} since it left main" in printed
    assert "merge main into the branch" in printed
    assert not log.exists(), "nothing is installed"
    assert git(home / "work", "rev-parse", "HEAD") == base


@pytest.mark.parametrize(
    ("names", "words"),
    [
        (["a"], "a"),
        (["a", "b"], "a and b"),
        (["a", "b", "c"], "a, b and c"),
    ],
)
def test_names_are_listed_as_words(names: list[str], words: str) -> None:
    assert agent_runner.listed(names) == words
    assert agent_runner.listed(names, "or") == words.replace("and", "or")


def test_a_manifest_main_changed_after_the_branch_left_it_doesnt_stop_a_later_run(
    machine: LocalMachine,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """With real git. The comparison is with `main` where the branch left it, and not with its head."""
    origin, _, sha = later_run_origin(tmp_path, {"backend/marker.txt": "an earlier run's\n"})
    (origin / "backend" / "uv.lock").write_text("main moved on\n")
    git(origin, "add", ".")
    git(origin, "commit", "-q", "-m", "Later")
    monkeypatch.setattr(agent_runner, "github_remote", lambda repo: origin.as_uri())
    log = record_installs(machine, tmp_path)

    status, printed = run(monkeypatch, capsys, ["clone"], SHA=sha, GH_REPO="example/site")
    assert status == 0, printed
    status, printed = run(monkeypatch, capsys, ["install"], SHA=sha)
    assert status == 0, printed
    assert log.read_text() == "main's\n" * 3
    assert git(home / "work", "rev-parse", "HEAD") == sha


def test_the_agent_is_kept_from_every_file_the_installs_read() -> None:
    """The prompt names those the path rule lets a commit touch, and the path rule refuses the rest."""
    sentence = agent_runner.PROMPT.split("Don't add, change or remove a file named")[1].split(":")[0]
    named = sentence.replace(",", " ").split()
    for name in agent_runner.INSTALL_INPUTS:
        refused = agent_runner.forbidden_path(f"backend/{name}", OWN_HANDOFF) is not None
        assert refused == name.startswith("."), name
        assert (name in named) != refused, name


def test_an_install_that_fails_fails_the_job(
    machine: LocalMachine,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (home / "work" / "backend").mkdir(parents=True)
    fake_git(machine, tmp_path)
    fake_tools(machine, tmp_path, {"sync --locked": 1})
    status, printed = run(monkeypatch, capsys, ["install"], SHA=SHA)
    assert status == 1
    assert "uv sync exited 1" in printed
    assert [each.argv[0] for each in machine.units] == [agent_runner.GIT, agent_runner.GIT, agent_runner.UV]


def test_a_file_reaches_the_agents_home_on_a_units_standard_input(machine: LocalMachine, home: Path) -> None:
    target = f"{home}/work/var/agent-fix/issue.md"
    agent_runner.deliver(b"# Issue 7\n", target)
    assert Path(target).read_bytes() == b"# Issue 7\n"
    [only] = machine.units
    assert only.argv[:2] == ["/usr/bin/bash", "-c"]
    assert only.argv[-1] == target
    assert set(agent_runner.NETWORK["closed"]) <= set(only.properties)
    assert not any(argv[:2] == ["/usr/bin/sudo", "install"] for argv in machine.calls)


def test_a_file_outside_the_agents_home_isnt_delivered(machine: LocalMachine, tmp_path: Path) -> None:
    with pytest.raises(AssertionError):
        agent_runner.deliver(b"x", str(tmp_path / "elsewhere"))
    assert machine.units == []


def test_a_delivery_that_fails_raises(machine: LocalMachine, home: Path) -> None:
    (home / "work").write_text("a file where a folder should be")
    with pytest.raises(agent_issue.AgentIssueError):
        agent_runner.deliver(b"x", f"{home}/work/var/issue.md")


# --- the session ----------------------------------------------------------------------------------


FAKE_SESSION = """
import json, os, pathlib, sys, urllib.request
prompt = sys.stdin.read()
seen = {{"argv": sys.argv[1:], "env": dict(os.environ), "prompt": prompt}}
pathlib.Path({record!r}).write_text(json.dumps(seen))
body = json.dumps({{"model": "claude-sonnet-5-5", "max_tokens": 1, "messages": []}})
request = urllib.request.Request(os.environ["ANTHROPIC_BASE_URL"] + "/v1/messages", data=body.encode(),
    headers={{"x-api-key": os.environ["ANTHROPIC_API_KEY"], "content-type": "application/json"}})
urllib.request.urlopen(request, timeout=10).read()
if {init!r}:
    print(json.dumps({{"type": "system", "subtype": "init", "tools": []}}))
if {result!r}:
    print(json.dumps({{"type": "result", "subtype": "error_during_execution"}}))
print("::error::the agent's own line")
print("##[group]and another", file=sys.stderr)
"""


@pytest.fixture
def session_desk(
    machine: LocalMachine, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Any]:
    """A stand-in for Claude Code, and the scripted API behind the proxy in place of Anthropic's."""
    (home / "work").mkdir()
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    with agent_api.ScriptedApi("true") as api:
        monkeypatch.setattr(agent_runner, "UPSTREAM", agent_api.Upstream("127.0.0.1", api.port, tls=False))
        yield api


def fake_session(machine: LocalMachine, tmp_path: Path, init_: bool = True, result: bool = False) -> Path:
    record = tmp_path / "session.json"
    script = tmp_path / "fake_session.py"
    script.write_text(FAKE_SESSION.format(record=str(record), init=init_, result=result))
    machine.programs[agent_runner.CLAUDE] = [PY, str(script)]
    return record


def test_the_key_stays_with_the_runner_and_the_session_reaches_the_api_through_the_proxy(
    session_desk: Any,
    machine: LocalMachine,
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    record = fake_session(machine, tmp_path)
    status, printed = run(monkeypatch, capsys, ["session"])
    assert status == 0, printed
    assert "ANTHROPIC_API_KEY" not in os.environ
    [only] = machine.units
    assert "ANTHROPIC_API_KEY" not in only.runner_names
    assert KEY not in " ".join(machine.calls[-2])
    assert only.argv == [agent_runner.CLAUDE, *agent_runner.flags()]
    assert only.cwd == f"{home}/work"
    assert f"RuntimeMaxSec={agent_runner.SESSION_LIMIT_SECONDS}" in only.properties
    assert set(agent_runner.NETWORK["closed"]) <= set(only.properties)
    seen = json.loads(record.read_text())
    assert seen["prompt"] == agent_runner.PROMPT
    assert KEY not in json.dumps(seen)
    assert seen["env"]["ANTHROPIC_API_KEY"] == agent_api.PLACEHOLDER
    assert set(only.env) == {
        "PATH",
        "LANG",
        "CI",
        "ANTHROPIC_BASE_URL",
        *dict(agent_runner.SESSION_ENVIRONMENT),
    }
    [asked] = session_desk.requests
    assert asked["key"] == KEY
    assert only.env["ANTHROPIC_BASE_URL"].startswith("http://127.0.0.1:")
    assert "POST /v1/messages 200" in printed
    assert KEY not in printed
    log = tmp_path / "runner-temp" / "agent-fix-session" / "session.jsonl"
    assert json.loads(log.read_text().splitlines()[0])["subtype"] == "init"
    assert (log.parent / "ended").read_text() == "returned"


def test_a_session_whose_unit_ran_out_of_time_leaves_a_note_saying_so(
    session_desk: Any,
    machine: LocalMachine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = tmp_path / "sleeper.py"
    script.write_text(SLEEPER)
    machine.programs[agent_runner.CLAUDE] = [PY, str(script)]
    monkeypatch.setattr(agent_runner, "SESSION_LIMIT_SECONDS", 2)
    monkeypatch.setattr(agent_runner, "BACKSTOP_SECONDS", -1)
    status, printed = run(monkeypatch, capsys, ["session"])
    assert status == 1
    assert "ran out of time: yes" in printed
    note = tmp_path / "runner-temp" / "agent-fix-session" / "ended"
    assert note.read_text() == "limit"


def test_a_session_whose_sandbox_failed_leaves_a_note_that_isnt_the_limits_and_shows_the_proxys_lines(
    session_desk: Any,
    machine: LocalMachine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_session(machine, tmp_path, result=True)
    # A process of the agent's is still alive once the unit has ended.
    machine.left = ["4242"]
    status, printed = run(monkeypatch, capsys, ["session"])
    assert status == 1
    assert "still alive after the unit" in printed
    assert "POST /v1/messages 200" in printed
    note = tmp_path / "runner-temp" / "agent-fix-session" / "ended"
    assert note.read_text() == "fault"
    log = agent_runner.session_log()
    assert agent_runner.how_it_ended(log, note.read_text()) == "error"


@pytest.mark.parametrize(
    ("error", "noted"),
    [
        # With no note `pack` would say the time limit, which isn't red.
        pytest.param(OSError("the unit couldn't be started"), "fault", id="a fault on the runner's side"),
        # GitHub ends a step at its limit with an interrupt. That is the time limit, and no fault of the
        # sandbox's, so nothing is noted and `pack` reads the missing note as the limit.
        pytest.param(KeyboardInterrupt(), None, id="the step ended from outside"),
    ],
)
def test_a_session_that_fails_on_the_runners_side_notes_a_fault_and_one_interrupted_notes_nothing(
    session_desk: Any,
    machine: LocalMachine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: BaseException,
    noted: str | None,
) -> None:
    def fails(*args: Any, **kwargs: Any) -> Any:
        raise error

    monkeypatch.setattr(agent_runner, "boxed", fails)
    with pytest.raises(type(error)):
        run(monkeypatch, capsys, ["session"])
    note = tmp_path / "runner-temp" / "agent-fix-session" / "ended"
    assert (note.read_text() if note.exists() else None) == noted


def test_a_session_whose_log_has_no_init_fails_and_shows_its_errors_quoted(
    session_desk: Any,
    machine: LocalMachine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_session(machine, tmp_path, init_=False)
    status, printed = run(monkeypatch, capsys, ["session"])
    assert status == 1
    assert "no init message" in printed
    assert "and another" in printed


def test_a_session_whose_log_has_messages_but_no_init_fails(
    session_desk: Any,
    machine: LocalMachine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_session(machine, tmp_path, init_=False, result=True)
    status, printed = run(monkeypatch, capsys, ["session"])
    assert status == 1
    assert "no init message" in printed


@pytest.mark.parametrize("key", ["", f"{KEY}\nmore", f" {KEY}"])
def test_a_session_without_a_key_of_one_line_never_starts(
    session_desk: Any,
    machine: LocalMachine,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    key: str,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    status, printed = run(monkeypatch, capsys, ["session"])
    assert status == 1
    assert "ANTHROPIC_API_KEY" in printed
    assert machine.units == []
    assert key.strip() == "" or key.strip().split("\n")[0] not in printed


def test_claude_codes_flags_are_these() -> None:
    assert agent_runner.flags(150) == [
        "--print",
        "--output-format",
        "stream-json",
        "--verbose",
        "--model",
        "claude-sonnet-5-5",
        "--max-turns",
        "150",
        "--restricted",
        "--settings",
        '{"includeCoAuthoredBy":false}',
        "--tools",
        "Read,Grep,Glob,Edit,Write,Bash",
        "--strict-mcp-config",
        "--permission-mode",
        "default",
        "--permission-prompts",
        "none",
        "--no-session-persistence",
        "--allowedTools",
        "Read,Grep,Glob,Edit,Write,Bash",
        "--disallowedTools",
        "NotebookEdit,WebFetch,WebSearch",
        "--json-schema",
        json.dumps(agent_runner.REPORT_SCHEMA, separators=(",", ":")),
    ]
    assert agent_runner.flags() == agent_runner.flags(150)
    assert agent_runner.flags(6)[7] == "6"


def test_the_tools_are_named_once() -> None:
    assert agent_runner.TOOLS == ("Read", "Grep", "Glob", "Edit", "Write", "Bash")
    assert {*agent_runner.TOOLS, "StructuredOutput"} == agent_runner.SESSION_TOOLS
    assert sorted(agent_runner.SESSION_TOOLS) == FIX_TOOLS


# --- the prompt -----------------------------------------------------------------------------------


def test_the_prompt_says_what_the_work_must_not_touch_and_how_commits_are_written() -> None:
    prompt = " ".join(agent_runner.PROMPT.split())
    for words in (
        "var/agent-fix/issue.md",
        "CLAUDE.md",
        "docs/handoffs/_template.md",
        "date -u",
        "on its own",
        "no trailer",
        "under 600 words",
        ".github/",
        "Don't change the name or address the commits carry",
    ):
        assert words in prompt, words
    for outcome in agent_runner.OUTCOMES:
        assert outcome in prompt, outcome
    assert "${{" not in prompt


def test_the_prompt_says_the_network_is_closed_and_the_end_to_end_suite_cant_run() -> None:
    prompt = " ".join(agent_runner.PROMPT.split())
    assert "The network is closed" in prompt
    assert "waits until its own timeout" in prompt
    assert "new dependency" in prompt
    assert "needs_answer" in prompt
    assert "pnpm e2e" in prompt
    assert "no browsers" in prompt


def test_the_prompt_names_each_kind_of_message_push_refuses_and_how_to_write_around_it() -> None:
    rule = " ".join(agent_runner.COMMIT_RULE.split())
    assert rule in " ".join(agent_runner.PROMPT.split())
    for shape, reason in agent_fix.NOTIFYING:
        assert shape.search(rule), reason
    for around in ("the pytest.mark.parametrize decorator", "types/node", "issue 12", "the colour 343942"):
        assert around in rule
        assert agent_fix.notifying(around) is None, around


def test_the_prompt_has_the_agent_read_its_messages_again_before_it_reports() -> None:
    """One message that breaks the rule refuses the whole run's work, so the agent is told to look."""
    prompt = " ".join(agent_runner.PROMPT.split())
    assert (
        "Before you give your report, read the messages of the commits you made in this run again" in prompt
    )
    assert prompt.index(" ".join(agent_runner.COMMIT_RULE.split())) < prompt.index(
        "Before you give your report"
    )


def test_the_path_rule_in_the_prompt_names_the_names_with_a_part_between() -> None:
    assert "CLAUDE.local.md" in agent_runner.PATH_RULE
    assert " ".join(agent_runner.PATH_RULE.split()) in " ".join(agent_runner.PROMPT.split())


def test_the_commit_rule_names_any_at_web_addresses_and_how_to_write_around_them() -> None:
    rule = " ".join(agent_runner.COMMIT_RULE.split())
    for words in (
        "an @ anywhere",
        "name@example.org",
        "https://example.org",
        "www.example.org",
        "#12",
        "the colour #343942",
        "GH-12",
        "github.com/someone",
        "no address at all",
        "a path in the repository",
        "the pytest.mark.parametrize decorator",
        '"issue 12"',
    ):
        assert words in rule, words


def test_the_prompt_says_the_rules_are_mains_and_the_branchs_copies_are_the_last_runs_work() -> None:
    prompt = " ".join(agent_runner.PROMPT.split())
    for words in (
        "The rules are the ones on main",
        "git show origin/main:CLAUDE.md",
        "git show origin/main:<path>",
        "as the last run's work",
        "check like the handoff",
    ):
        assert words in prompt, words
    assert "the area docs it points to for the code you will touch, and follow their rules" not in prompt


def test_the_prompt_names_every_path_rule_push_enforces() -> None:
    prompt = " ".join(agent_runner.PROMPT.split())
    for name in (*agent_runner.ALLOWED_DOT_NAMES, *agent_runner.STEERING_NAMES, agent_runner.HANDOFFS_DIR):
        assert name in prompt, name
    assert "printable ASCII" in prompt


# --- the paths a commit may not touch -------------------------------------------------------------


OWN_HANDOFF = "docs/handoffs/issue-7-handoff.md"


@pytest.mark.parametrize(
    "path",
    [
        # The names the old list held.
        ".github/workflows/ci.yml",
        ".claude/settings.json",
        ".mcp.json",
        ".vscode/settings.json",
        ".devcontainer/devcontainer.json",
        ".cursor/rules.md",
        ".cursorrules",
        ".envrc",
        ".lfsconfig",
        ".gitmodules",
        ".husky/pre-commit",
        ".pre-commit-config.yaml",
        "CLAUDE.md",
        "frontend/CLAUDE.md",
        "backend/agents.md",
        "frontend/.gitattributes",
        # Names the old list missed.
        ".npmrc",
        "frontend/.npmrc",
        ".pnpmfile.cjs",
        ".env",
        "backend/.env",
        ".python-version",
        "GEMINI.md",
        "docs/gemini.md",
        # The same names with a part between, which Claude Code loads as memory too.
        "CLAUDE.local.md",
        "backend/CLAUDE.local.md",
        "claude.local.md",
        "docs/AGENTS.override.md",
        "frontend/Gemini.a.b.md",
        ".idea/workspace.xml",
        ".zed/settings.json",
        ".mailmap",
        ".dockerignore",
        # Spellings a case-folding disk reads as the real names.
        "agent\u017f.md",
        ".gitattribute\u017f",
        "docs/handoff\u017f/x.md",
        ".GitHub/workflows/x.yml",
        "Frontend/.VSCode/settings.json",
        "Docs/Handoffs/_Template.md",
        # Other handoffs.
        "docs/handoffs/other-handoff.md",
        "docs/handoffs/issue-70-handoff.md",
        "docs/handoffs/_template.md",
    ],
)
def test_a_path_that_steers_a_maintainers_tools_or_hides_the_diff_is_refused(path: str) -> None:
    # The script's own sentence, whatever path the agent chose.
    assert agent_runner.forbidden_path(path, OWN_HANDOFF) in (agent_runner.STEERING, agent_runner.NOT_ASCII)


@pytest.mark.parametrize(
    "path",
    [
        ".gitignore",
        "frontend/.gitignore",
        "var/.gitkeep",
        "backend/.env.example",
        "frontend/.GitIgnore",
        "frontend/src/claude.ts",
        "frontend/src/claude.local.ts",
        "docs/architecture/agents-and-claude.md",
        "docs/claude-code.md",
        "docs/claudes.md",
        "docs/CLAUDE.md.txt",
        "docs/claude-local.md",
        "docs/agents.mdx",
        "backend/src/fieldclub/main.py",
        OWN_HANDOFF,
        "Docs/Handoffs/Issue-7-Handoff.md",
    ],
)
def test_an_ordinary_path_the_three_allowed_dot_names_and_the_issues_handoff_may_change(path: str) -> None:
    assert agent_runner.forbidden_path(path, OWN_HANDOFF) is None


@pytest.mark.parametrize("path", ["agent\u017f.md", "caf\u00e9.txt", "a\tb.txt", "a\x7fb.txt"])
def test_a_path_outside_printable_ascii_is_refused_in_plain_words(path: str) -> None:
    reason = agent_runner.forbidden_path(path, OWN_HANDOFF)
    assert reason is not None
    assert "printable ASCII" in reason
