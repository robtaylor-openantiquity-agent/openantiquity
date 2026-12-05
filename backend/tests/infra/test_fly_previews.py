"""`infra/fly_previews.py` gives a pull request one of ten preview apps, deploys it there and gives it up.

The script is run for real, with the repository's own settings, against a
stand-in `fly` that keeps the machines and volumes of each app in a file and
records every call, with the token it was given.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "infra" / "fly_previews.py"
SETTINGS = tomllib.loads((REPO_ROOT / "infra" / "fly" / "preview-slots.toml").read_text())
DB_APP = "openantiquity-previews-db"
APPS = [f"openantiquity-preview-{slot:02d}" for slot in range(1, 11)]
COMMIT = "c" * 40
# What `claim` exits with when every slot is taken: its own, not argparse's 2 or a failure's 1.
ALL_TAKEN = 3

FAKE_FLY = r"""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
state_path = os.environ["FAKE_FLY_STATE"]
with open(state_path) as f:
    state = json.load(f)
with open(os.environ["FAKE_FLY_LOG"], "a") as out:
    out.write(json.dumps({"args": args, "token": os.environ.get("FLY_API_TOKEN")}) + "\n")

def value(*names):
    for i, arg in enumerate(args):
        if arg in names:
            return args[i + 1]
    return None

def values(*names):
    return [args[i + 1] for i, arg in enumerate(args) if arg in names]

app = state["apps"].setdefault(value("--app", "-a"), {"machines": [], "volumes": []})

def save():
    with open(state_path, "w") as f:
        json.dump(state, f)

state["counter"] = state.get("counter", 0) + 1
if args[:2] == ["machine", "list"]:
    print(json.dumps(app["machines"]))
elif args[:2] == ["volumes", "list"]:
    print(json.dumps(app["volumes"]))
elif args[:2] == ["volumes", "fork"]:
    if args[2] not in [v["id"] for v in app["volumes"]]:
        sys.exit("Error: volume not found")
    volume = {"id": f"vol_fork{state['counter']}", "name": value("--name", "-n"), "state": "hydrating"}
    app["volumes"].append(volume)
    print(json.dumps(volume))
elif args[:2] == ["machine", "run"]:
    name = value("--name", "-n")
    if name in state.get("taken", []) or name in [m["name"] for m in app["machines"]]:
        sys.exit("Error: could not create machine: unique machine name violation")
    if state.get("fail_run"):
        sys.exit("Error: out of capacity in lhr")
    metadata = dict(pair.split("=", 1) for pair in values("--metadata", "-m"))
    app["machines"].append({
        "id": f"m{state['counter']}", "name": name, "state": "started",
        "created_at": "2026-12-05T10:00:00Z", "config": {"metadata": metadata},
    })
elif args[:2] == ["machine", "destroy"]:
    app["machines"] = [m for m in app["machines"] if m["id"] != args[2]]
elif args[:2] == ["volumes", "destroy"]:
    app["volumes"] = [v for v in app["volumes"] if v["id"] != args[2]]
elif args[:2] == ["ssh", "console"]:
    if "pg_isready" in value("--command", "-C"):
        if state.get("not_ready"):
            print("/var/run/postgresql:5432 - no response")
            sys.exit(2)
        print("/var/run/postgresql:5432 - accepting connections")
elif args[:1] == ["deploy"]:
    if state.get("fail_deploy"):
        sys.exit(1)
save()
"""


def machine(
    name: str, metadata: dict[str, str] | None = None, machine_id: str | None = None
) -> dict[str, Any]:
    return {
        "id": machine_id or f"id-{name}",
        "name": name,
        "state": "started",
        "created_at": "2026-12-04T09:30:00Z",
        "config": {"metadata": metadata or {}},
    }


def slot_machine(slot: int, pr: int) -> dict[str, Any]:
    group = f"preview-{slot:02d}"
    return machine(group, {"fly_process_group": group, "pr": str(pr)})


TEMPLATE_MACHINE = machine("template", {"fly_process_group": "template"}, "id-template")
TEMPLATE_VOLUME = {"id": "vol_template", "name": "template", "state": "created"}


class Fly:
    """The stand-in's state, and what it was asked."""

    def __init__(self, root: Path) -> None:
        self.bin = root / "bin"
        self.bin.mkdir()
        stand_in = self.bin / "fly"
        stand_in.write_text(FAKE_FLY)
        stand_in.chmod(stand_in.stat().st_mode | stat.S_IXUSR)
        self.state_path = root / "state.json"
        self.log = root / "fly.jsonl"
        self.write(
            {
                "apps": {
                    DB_APP: {"machines": [TEMPLATE_MACHINE], "volumes": [TEMPLATE_VOLUME]},
                    **{app: {"machines": [], "volumes": []} for app in APPS},
                }
            }
        )

    def read(self) -> dict[str, Any]:
        return json.loads(self.state_path.read_text())

    def write(self, state: dict[str, Any]) -> None:
        self.state_path.write_text(json.dumps(state))

    def update(self, **values: Any) -> None:
        self.write(self.read() | values)

    def add(self, app: str, kind: str, *entries: dict[str, Any]) -> None:
        state = self.read()
        state["apps"][app][kind].extend(entries)
        self.write(state)

    def machines(self, app: str = DB_APP) -> list[dict[str, Any]]:
        return self.read()["apps"][app]["machines"]

    def volumes(self, app: str = DB_APP) -> list[dict[str, Any]]:
        return self.read()["apps"][app]["volumes"]

    def calls(self) -> list[dict[str, Any]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def commands(self) -> list[list[str]]:
        return [call["args"] for call in self.calls()]


@pytest.fixture
def fly(tmp_path: Path) -> Fly:
    return Fly(tmp_path)


def run(fly: Fly, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    environ = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("FLY_TOKEN_", "FLY_API_TOKEN", "FLY_ACCESS_TOKEN"))
    }
    environ |= {
        "PATH": f"{fly.bin}{os.pathsep}{os.environ['PATH']}",
        "FAKE_FLY_STATE": str(fly.state_path),
        "FAKE_FLY_LOG": str(fly.log),
        **env,
    }
    command = [sys.executable, str(SCRIPT), *args]
    return subprocess.run(command, env=environ, capture_output=True, text=True, timeout=60, check=False)


def flag(command: list[str], *names: str) -> list[str]:
    """Every value given to a flag, in order."""
    return [command[i + 1] for i, arg in enumerate(command) if arg in names]


def made(fly: Fly, *head: str) -> list[list[str]]:
    return [command for command in fly.commands() if command[: len(head)] == list(head)]


# claim


def test_claim_takes_the_lowest_free_slot_and_starts_its_database_on_a_fork(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(1, 7), slot_machine(3, 9))

    result = run(fly, "claim", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "02"
    (fork,) = made(fly, "volumes", "fork")
    assert fork[2] == "vol_template"
    assert flag(fork, "--app") == [DB_APP]
    assert flag(fork, "--name") == ["preview_02"]
    (started,) = made(fly, "machine", "run")
    assert started[2] == SETTINGS["database"]["image"]
    assert flag(started, "--app") == [DB_APP]
    assert flag(started, "--name") == ["preview-02"]
    assert flag(started, "--metadata") == ["fly_process_group=preview-02", "pr=42"]
    (forked,) = [volume for volume in fly.volumes() if volume["name"] == "preview_02"]
    assert flag(started, "--volume") == [f"{forked['id']}:{SETTINGS['database']['mount']}"]
    assert flag(started, "--vm-size") == ["shared-cpu-1x"]
    assert flag(started, "--vm-memory") == ["1024"]
    assert flag(started, "--env") == ["PGDATA=/var/lib/postgresql/data/pgdata"]
    # Postgres gets time to shut down cleanly when the machine is stopped.
    (config,) = flag(started, "--machine-config")
    assert json.loads(config) == {"stop_config": {"timeout": "120s", "signal": "SIGINT"}}
    command = started[started.index("--") + 1 :]
    assert command[:3] == ["postgres", "-c", "wal_level=minimal"]


def test_claim_waits_for_the_database_and_drops_a_half_made_copy(fly: Fly) -> None:
    result = run(fly, "claim", "--pr", "42")

    assert result.returncode == 0, result.stderr
    entered = made(fly, "ssh", "console")
    assert [flag(command, "--app") for command in entered] == [[DB_APP]] * len(entered)
    (machine_id,) = {flag(command, "--machine")[0] for command in entered}
    assert machine_id == next(m["id"] for m in fly.machines() if m["name"] == "preview-01")
    asked = [flag(command, "--command")[0] for command in entered]
    assert "pg_isready -U postgres" in asked[0]
    # Both leftovers of a nightly copy the fork may hold.
    assert "DROP DATABASE IF EXISTS incoming WITH (FORCE)" in " ".join(asked[1:])
    assert "DROP DATABASE IF EXISTS site_old WITH (FORCE)" in " ".join(asked[1:])


def test_a_second_claim_for_the_same_pull_request_makes_nothing(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(1, 7), slot_machine(4, 42))

    result = run(fly, "claim", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "04"
    assert made(fly, "volumes", "fork") == []
    assert made(fly, "machine", "run") == []


def test_a_slot_taken_meanwhile_moves_the_claim_on_and_removes_the_fork(fly: Fly) -> None:
    # Another pull request made preview-01 between this one's list and its run.
    fly.update(taken=["preview-01"])

    result = run(fly, "claim", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "02"
    forks = made(fly, "volumes", "fork")
    assert [flag(command, "--name") for command in forks] == [["preview_01"], ["preview_02"]]
    assert [volume["name"] for volume in fly.volumes()] == ["template", "preview_02"]
    (destroyed,) = made(fly, "volumes", "destroy")
    assert flag(destroyed, "--app") == [DB_APP]
    assert destroyed[2].startswith("vol_fork")


def test_any_other_failure_removes_the_fork_and_stops(fly: Fly) -> None:
    fly.update(fail_run=True)

    result = run(fly, "claim", "--pr", "42")

    assert result.returncode not in (0, ALL_TAKEN)
    assert len(made(fly, "volumes", "fork")) == 1
    assert [volume["name"] for volume in fly.volumes()] == ["template"]
    assert "out of capacity" in result.stderr


def test_when_all_ten_are_taken_claim_says_so_with_its_own_status(fly: Fly) -> None:
    fly.add(DB_APP, "machines", *(slot_machine(slot, 100 + slot) for slot in range(1, 11)))

    result = run(fly, "claim", "--pr", "42")

    assert result.returncode == ALL_TAKEN
    assert "All 10 previews are taken" in result.stderr
    assert made(fly, "volumes", "fork") == []


def test_a_database_that_never_answers_fails_the_claim_after_the_wait(fly: Fly) -> None:
    fly.update(not_ready=True)

    result = run(fly, "claim", "--pr", "42", "--wait", "0")

    assert result.returncode not in (0, ALL_TAKEN)
    assert "pg_isready" in result.stderr
    assert not [c for c in fly.commands() if "DROP DATABASE" in " ".join(c)]


def test_a_pull_request_number_must_be_a_number(fly: Fly) -> None:
    result = run(fly, "claim", "--pr", "42; rm -rf /")

    assert result.returncode != 0
    assert fly.calls() == []


# deploy


def test_deploy_sends_the_commit_to_the_pull_request_s_app(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(3, 42))

    result = run(fly, "deploy", "--pr", "42", "--commit", COMMIT)

    assert result.returncode == 0, result.stderr
    (deploy,) = made(fly, "deploy")
    assert deploy[1] == str(REPO_ROOT)
    assert flag(deploy, "--app") == ["openantiquity-preview-03"]
    assert flag(deploy, "--config") == [str(REPO_ROOT / "infra" / "fly" / "preview.toml")]
    assert flag(deploy, "--dockerfile") == [str(REPO_ROOT / "infra" / "Dockerfile")]
    assert flag(deploy, "--image-label") == [COMMIT]
    assert flag(deploy, "--wait-timeout") == ["10m"]
    assert "--remote-only" in deploy
    assert "--ha=false" in deploy
    # The apps' addresses are allocated once, at set-up; a deploy never adds one.
    assert "--no-public-ips" in deploy
    assert flag(deploy, "--env") == [
        "FIELDCLUB_PUBLIC_URL=https://openantiquity-preview-03.fly.dev",
        "FIELDCLUB_S3_PREFIX=preview-03",
        "FIELDCLUB_PREVIEW=42",
    ]
    assert made(fly, "volumes", "fork") == []


def test_deploy_without_a_slot_is_refused(fly: Fly) -> None:
    result = run(fly, "deploy", "--pr", "42", "--commit", COMMIT)

    assert result.returncode != 0
    assert made(fly, "deploy") == []
    assert "claim" in result.stderr


def test_deploy_passes_fly_s_failure_on(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(3, 42))
    fly.update(fail_deploy=True)

    assert run(fly, "deploy", "--pr", "42", "--commit", COMMIT).returncode == 1


def test_a_short_commit_is_refused(fly: Fly) -> None:
    result = run(fly, "deploy", "--pr", "42", "--commit", "abc123")

    assert result.returncode != 0
    assert fly.calls() == []


# release


def test_release_removes_the_preview_s_machines_its_database_and_its_volumes(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(2, 7), slot_machine(3, 42))
    fly.add(
        DB_APP,
        "volumes",
        {"id": "vol_a", "name": "preview_03", "state": "created"},
        # A fork a failed claim left behind.
        {"id": "vol_b", "name": "preview_03", "state": "created"},
        {"id": "vol_c", "name": "preview_02", "state": "created"},
    )
    app = "openantiquity-preview-03"
    fly.add(app, "machines", machine("web-1", machine_id="w1"), machine("web-2", machine_id="w2"))

    result = run(fly, "release", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert fly.machines(app) == []
    assert [m["name"] for m in fly.machines()] == ["template", "preview-02"]
    assert [v["id"] for v in fly.volumes()] == ["vol_template", "vol_c"]
    destroyed = [c for c in fly.commands() if c[1:2] == ["destroy"]]
    # The app's machines first, then the database, then its volumes.
    assert [(c[0], c[2]) for c in destroyed] == [
        ("machine", "w1"),
        ("machine", "w2"),
        ("machine", "id-preview-03"),
        ("volumes", "vol_a"),
        ("volumes", "vol_b"),
    ]


def test_release_of_a_pull_request_with_no_slot_is_not_an_error(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(2, 7))

    result = run(fly, "release", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert [c for c in fly.commands() if c[1:2] == ["destroy"]] == []
    assert "no preview" in result.stdout


def test_release_never_names_another_app_and_never_destroys_the_template(fly: Fly) -> None:
    # A template carrying the pull request's metadata must still be left alone.
    template = machine("template", {"fly_process_group": "template", "pr": "42"}, "id-template")
    fly.write({"apps": {DB_APP: {"machines": [template], "volumes": [TEMPLATE_VOLUME]}}})

    result = run(fly, "release", "--pr", "42")

    assert result.returncode != 0
    assert fly.machines() == [template]
    assert fly.volumes() == [TEMPLATE_VOLUME]
    for command in fly.commands():
        assert flag(command, "--app", "-a")[0] in {DB_APP, *APPS}
        assert "apps" not in command[:1]


def test_release_leaves_the_template_alone(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(3, 42))

    run(fly, "release", "--pr", "42")

    assert TEMPLATE_VOLUME in fly.volumes()
    assert TEMPLATE_MACHINE in fly.machines()


# status


def test_status_says_what_holds_each_slot(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(2, 42))

    result = run(fly, "status")

    assert result.returncode == 0, result.stderr
    lines = result.stdout.strip().splitlines()
    assert len(lines) == 10
    assert lines[0] == "01 free"
    assert lines[1] == "02 pull request 42, since 2026-12-04T09:30:00Z"
    assert made(fly, "machine", "list") == [["machine", "list", "--app", DB_APP, "--json"]]


# tokens and dry runs


def tokens() -> dict[str, str]:
    found = {f"FLY_TOKEN_PREVIEW_{slot:02d}": f"FlyV1 secret-app-{slot:02d}" for slot in range(1, 11)}
    return found | {"FLY_TOKEN_PREVIEWS_DB": "FlyV1 secret-db"}


def test_each_app_gets_its_own_token_and_no_token_is_ever_shown(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(5, 42))
    fly.add("openantiquity-preview-05", "machines", machine("web", machine_id="w1"))
    every = tokens()

    results = [
        run(fly, "claim", "--pr", "43", **every),
        run(fly, "deploy", "--pr", "42", "--commit", COMMIT, **every),
        run(fly, "release", "--pr", "42", **every),
        run(fly, "status", **every),
    ]

    for result in results:
        assert result.returncode == 0, result.stderr
        for token in every.values():
            assert token not in result.stdout + result.stderr
    for call in fly.calls():
        app = flag(call["args"], "--app")[0]
        expected = "FLY_TOKEN_PREVIEWS_DB" if app == DB_APP else f"FLY_TOKEN_PREVIEW_{app[-2:]}"
        assert call["token"] == every[expected], call["args"]
        for token in every.values():
            assert token not in " ".join(call["args"])


def test_without_tokens_fly_runs_on_the_caller_s_own_login(fly: Fly) -> None:
    run(fly, "status")

    assert [call["token"] for call in fly.calls()] == [None]


def test_another_app_s_token_never_reaches_fly(fly: Fly) -> None:
    # Only the one token for the app named is given; the others are kept out of fly's environment.
    fly.add(DB_APP, "machines", slot_machine(5, 42))
    log = fly.bin.parent / "env.txt"
    (fly.bin / "fly").write_text(
        FAKE_FLY + f"\nopen({str(log)!r}, 'a').write(' '.join(sorted(os.environ)) + '\\n')\n"
    )

    run(fly, "deploy", "--pr", "42", "--commit", COMMIT, **tokens())

    names = log.read_text().split()
    assert not [name for name in names if name.startswith("FLY_TOKEN_")]


@pytest.mark.parametrize(
    "args",
    [
        ["claim", "--pr", "42"],
        ["deploy", "--pr", "42", "--commit", COMMIT],
        ["release", "--pr", "42"],
    ],
)
def test_dry_run_asks_fly_nothing(fly: Fly, args: list[str]) -> None:
    result = run(fly, "--dry-run", *args, **tokens())

    assert result.returncode == 0, result.stderr
    assert fly.calls() == []
    assert "fly " in result.stdout
    for token in tokens().values():
        assert token not in result.stdout + result.stderr
