"""`infra/fly_previews.py` gives a pull request one of ten preview apps, deploys it there and gives it up.

The script is run for real, with the repository's own settings, against a
stand-in `fly` that keeps the machines and volumes of each app in a file and
records every call, with the token it was given.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import tomllib
import types
from datetime import UTC, datetime, timedelta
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
from datetime import datetime, timezone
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

app_name = value("--app", "-a")
app = state["apps"].setdefault(app_name, {"machines": [], "volumes": []})

def save():
    with open(state_path, "w") as f:
        json.dump(state, f)

def fail(message):
    save()
    sys.exit(message)

state["counter"] = state.get("counter", 0) + 1
if args[:2] == ["machine", "list"]:
    # The template shows its state as it is for this many listings, then stopped.
    if "template_stops_after" in state:
        if state["template_stops_after"] > 0:
            state["template_stops_after"] -= 1
        else:
            del state["template_stops_after"]
            for m in app["machines"]:
                if m["name"] == "template":
                    m["state"] = "stopped"
    print(json.dumps(app["machines"]))
elif args[:2] == ["volumes", "list"]:
    print(json.dumps(app["volumes"]))
elif args[:2] == ["volumes", "fork"]:
    if args[2] not in [v["id"] for v in app["volumes"]]:
        fail("Error: volume not found")
    volume = {
        "id": f"vol_fork{state['counter']}", "name": value("--name", "-n"), "state": "hydrating",
        "attached_machine_id": None, "created_at": datetime.now(timezone.utc).isoformat(),
    }
    app["volumes"].append(volume)
    # A copy wakes the template just after this fork, and it runs for this many listings.
    if "wake_template_on_fork" in state:
        state["template_stops_after"] = state.pop("wake_template_on_fork")
        for m in app["machines"]:
            if m["name"] == "template":
                m["state"] = "started"
    print(json.dumps(volume))
elif args[:2] == ["machine", "run"]:
    name = value("--name", "-n")
    if name in state.get("taken", []) or name in [m["name"] for m in app["machines"]]:
        fail("Error: could not create machine: unique machine name violation")
    if state.get("fail_run"):
        fail("Error: out of capacity in lhr")
    metadata = dict(pair.split("=", 1) for pair in values("--metadata", "-m"))
    machine_id = f"m{state['counter']}"
    mounted = [spec.split(":", 1)[0] for spec in values("--volume", "-v")]
    for volume in app["volumes"]:
        if volume["id"] in mounted:
            volume["attached_machine_id"] = machine_id
    made = {
        "id": machine_id, "name": name, "state": "started",
        "created_at": "2026-12-05T10:00:00Z", "config": {"metadata": metadata},
    }
    if state.get("listing_lags"):
        state["lagging"] = made
    else:
        app["machines"].append(made)
    if state.get("fail_run_after_create"):
        fail("Error: timeout waiting for machine to start")
elif args[:2] == ["machine", "destroy"]:
    app["machines"] = [m for m in app["machines"] if m["id"] != args[2]]
    for volume in app["volumes"]:
        if volume.get("attached_machine_id") == args[2]:
            volume["attached_machine_id"] = None
    # Another run forks a volume for the slot while this one releases it.
    if app_name.endswith("-db") and state.get("fork_during_release"):
        app["volumes"].append(state.pop("fork_during_release"))
    if state.get("die_after_machine_destroy"):
        fail("Error: the runner was stopped")
elif args[:2] == ["volumes", "destroy"]:
    if state.get("volume_destroy_failures", 0) > 0:
        state["volume_destroy_failures"] -= 1
        fail("Error: volume is attached to a machine")
    app["volumes"] = [v for v in app["volumes"] if v["id"] != args[2]]
elif args[:2] == ["ssh", "console"]:
    command = value("--command", "-C")
    if state.get("hang_on") and state["hang_on"] in command:
        import time
        time.sleep(30)
    if "pg_isready" in command:
        if state.get("isready_silent"):
            pass
        elif state.get("not_ready"):
            print("/var/run/postgresql:5432 - no response")
            fail(2)
        elif state.get("recovering"):
            # What pg_isready prints for a server still in recovery.
            print("/var/run/postgresql:5432 - rejecting connections")
            fail(1)
        else:
            print("/var/run/postgresql:5432 - accepting connections")
    elif "DROP DATABASE" in command and state.get("fail_drop"):
        print("ERROR: permission denied", file=sys.stderr)
        fail(1)
elif args[:1] == ["deploy"]:
    if state.get("fail_deploy"):
        fail(1)
if state.get("lagging") and args[:2] == ["machine", "list"]:
    # The listing catches up after the first time it is read.
    app["machines"].append(state.pop("lagging"))
save()
"""


def machine(
    name: str,
    metadata: dict[str, str] | None = None,
    machine_id: str | None = None,
    state: str = "started",
) -> dict[str, Any]:
    return {
        "id": machine_id or f"id-{name}",
        "name": name,
        "state": state,
        "created_at": "2026-12-04T09:30:00Z",
        "config": {"metadata": metadata or {}},
    }


def slot_machine(slot: int, pr: int) -> dict[str, Any]:
    group = f"preview-{slot:02d}"
    return machine(group, {"fly_process_group": group, "pr": str(pr)})


def slot_volume(slot: int, volume_id: str, minutes_old: int, attached: str | None = None) -> dict[str, Any]:
    """A slot's volume as `fly volumes list --json` gives it."""
    made = datetime.now(UTC) - timedelta(minutes=minutes_old)
    return {
        "id": volume_id,
        "name": f"preview_{slot:02d}",
        "state": "created",
        "attached_machine_id": attached,
        "created_at": made.isoformat().replace("+00:00", "Z"),
    }


# The template sleeps between nightly copies.
TEMPLATE_MACHINE = machine("template", {"fly_process_group": "template"}, "id-template", "stopped")
TEMPLATE_VOLUME = {
    "id": "vol_template",
    "name": "template",
    "state": "created",
    "attached_machine_id": None,
    "created_at": "2026-11-01T00:00:00Z",
}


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

    def template_state(self, value: str) -> None:
        state = self.read()
        for found in state["apps"][DB_APP]["machines"]:
            if found["name"] == "template":
                found["state"] = value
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
        # The pull request's own prefix: the next pull request in the slot starts empty.
        "FIELDCLUB_S3_PREFIX=pr-42",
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

    result = run(fly, "release", "--pr", "42")

    assert result.returncode == 0, result.stderr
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

    assert fly.calls()
    assert [call["token"] for call in fly.calls()] == [None] * len(fly.calls())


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


# A claim or release cut short


def drops(fly: Fly) -> list[str]:
    return [c for call in made(fly, "ssh", "console") if "DROP" in (c := flag(call, "--command")[0])]


def test_a_claim_run_again_after_a_partial_claim_prepares_the_database(fly: Fly) -> None:
    # The first run started the machine and died before the database was ready.
    fly.add(DB_APP, "machines", slot_machine(2, 42))
    fly.add(DB_APP, "volumes", slot_volume(2, "vol_2", 30, attached="id-preview-02"))

    result = run(fly, "claim", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "02"
    assert made(fly, "volumes", "fork") == []
    entered = made(fly, "ssh", "console")
    assert {flag(c, "--machine")[0] for c in entered} == {"id-preview-02"}
    assert "pg_isready" in flag(entered[0], "--command")[0]
    assert len(drops(fly)) == 2


def test_a_held_slot_whose_database_never_answers_stays_held(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(2, 42))
    fly.update(not_ready=True)

    result = run(fly, "claim", "--pr", "42", "--wait", "0")

    assert result.returncode not in (0, ALL_TAKEN)
    assert [m["name"] for m in fly.machines()] == ["template", "preview-02"]


def test_a_listing_that_lags_behind_the_new_machine_still_prepares_it(fly: Fly) -> None:
    fly.update(listing_lags=True)

    result = run(fly, "claim", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "01"
    assert len(drops(fly)) == 2


def test_all_ten_taken_by_others_meanwhile_leaves_no_fork(fly: Fly) -> None:
    fly.update(taken=[f"preview-{slot:02d}" for slot in range(1, 11)])

    result = run(fly, "claim", "--pr", "42")

    assert result.returncode == ALL_TAKEN, result.stderr
    assert len(made(fly, "volumes", "fork")) == 10
    assert fly.volumes() == [TEMPLATE_VOLUME]


def test_a_drop_that_fails_fails_the_claim_and_keeps_the_slot(fly: Fly) -> None:
    fly.update(fail_drop=True)

    result = run(fly, "claim", "--pr", "42")

    assert result.returncode not in (0, ALL_TAKEN)
    assert "incoming" in result.stderr
    assert "preview-01" in [m["name"] for m in fly.machines()]


def test_pg_isready_that_exits_0_without_accepting_is_not_ready(fly: Fly) -> None:
    fly.update(isready_silent=True)

    result = run(fly, "claim", "--pr", "42", "--wait", "0")

    assert result.returncode not in (0, ALL_TAKEN)
    assert drops(fly) == []


def test_a_machine_made_by_a_failed_run_goes_before_its_fork_and_the_first_error_is_kept(fly: Fly) -> None:
    fly.update(fail_run_after_create=True)

    result = run(fly, "claim", "--pr", "42")

    assert result.returncode not in (0, ALL_TAKEN)
    assert "timeout waiting for machine to start" in result.stderr
    assert [m["name"] for m in fly.machines()] == ["template"]
    assert fly.volumes() == [TEMPLATE_VOLUME]
    destroyed = [c[0] for c in fly.commands() if c[1:2] == ["destroy"]]
    assert destroyed == ["machine", "volumes"]


def test_a_volume_still_attached_is_destroyed_on_a_later_try(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(3, 42))
    fly.add(DB_APP, "volumes", slot_volume(3, "vol_3", 30, attached="id-preview-03"))
    fly.update(volume_destroy_failures=1)

    result = run(fly, "release", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert fly.volumes() == [TEMPLATE_VOLUME]
    assert len(made(fly, "volumes", "destroy")) == 2


def test_a_volume_that_won_t_go_is_named_as_left(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(3, 42))
    fly.add(DB_APP, "volumes", slot_volume(3, "vol_3", 30, attached="id-preview-03"))
    fly.update(volume_destroy_failures=99)

    result = run(fly, "release", "--pr", "42")

    # The database machine is gone, so the slot is free: the release succeeds and warns.
    assert result.returncode == 0, result.stderr
    assert [m["name"] for m in fly.machines()] == ["template"]
    assert "vol_3" in result.stderr
    assert "next claim or release removes it" in result.stderr
    assert "held" not in result.stderr


def test_a_leftover_fly_won_t_destroy_doesn_t_stop_a_claim(fly: Fly) -> None:
    fly.add(DB_APP, "volumes", slot_volume(4, "vol_old", 30))
    fly.update(volume_destroy_failures=4)

    result = run(fly, "claim", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "01"
    assert "vol_old" in result.stderr


def test_a_volume_with_no_attachment_field_is_kept(fly: Fly) -> None:
    """A renamed field must not mark every running preview's volume as nobody's."""
    volume = slot_volume(4, "vol_unknown", 60)
    del volume["attached_machine_id"]
    fly.add(DB_APP, "volumes", volume)

    result = run(fly, "release", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert "vol_unknown" in [v["id"] for v in fly.volumes()]


def test_a_release_run_again_after_dying_half_way_finishes(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(3, 42))
    fly.add(DB_APP, "volumes", slot_volume(3, "vol_3", 30, attached="id-preview-03"))
    fly.update(die_after_machine_destroy=True)
    first = run(fly, "release", "--pr", "42")
    assert first.returncode != 0
    # The database machine went; its volume didn't.
    assert [v["id"] for v in fly.volumes()] == ["vol_template", "vol_3"]
    fly.update(die_after_machine_destroy=False)

    result = run(fly, "release", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert fly.volumes() == [TEMPLATE_VOLUME]


# Volumes that belong to nobody


def test_an_old_volume_nothing_mounts_is_removed_before_a_claim(fly: Fly) -> None:
    fly.add(
        DB_APP,
        "volumes",
        slot_volume(4, "vol_old", 16),
        # Just forked by a claim that hasn't started its machine yet.
        slot_volume(5, "vol_new", 2),
        # Mounted by a slot's machine.
        slot_volume(6, "vol_used", 60, attached="id-preview-06"),
    )
    fly.add(DB_APP, "machines", slot_machine(6, 7))

    result = run(fly, "claim", "--pr", "42")

    assert result.returncode == 0, result.stderr
    ids = [v["id"] for v in fly.volumes()]
    assert "vol_old" not in ids
    assert {"vol_template", "vol_new", "vol_used"} <= set(ids)
    # Before anything else is made.
    first_destroy = fly.commands().index(["volumes", "destroy", "vol_old", "--app", DB_APP, "--yes"])
    assert first_destroy < fly.commands().index(made(fly, "volumes", "fork")[0])


def test_release_removes_volumes_that_belong_to_nobody_even_with_no_slot(fly: Fly) -> None:
    fly.add(DB_APP, "volumes", slot_volume(4, "vol_old", 20), slot_volume(4, "vol_new", 1))

    result = run(fly, "release", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert [v["id"] for v in fly.volumes()] == ["vol_template", "vol_new"]


def test_release_leaves_a_fork_made_while_it_runs(fly: Fly) -> None:
    """Volumes are listed before the database machine goes, so a claim's new fork isn't among them."""
    fly.add(DB_APP, "machines", slot_machine(3, 42))
    fly.add(DB_APP, "volumes", slot_volume(3, "vol_3", 30, attached="id-preview-03"))
    fly.update(fork_during_release=slot_volume(3, "vol_other_claim", 0))

    result = run(fly, "release", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert [v["id"] for v in fly.volumes()] == ["vol_template", "vol_other_claim"]


def test_status_lists_volumes_that_belong_to_nobody(fly: Fly) -> None:
    fly.add(DB_APP, "volumes", slot_volume(4, "vol_old", 20))

    result = run(fly, "status")

    lines = result.stdout.strip().splitlines()
    assert len(lines) == 11
    assert lines[-1].startswith("preview_04 vol_old belongs to nobody")
    assert made(fly, "volumes", "destroy") == []


# A pull request that holds two slots


def test_release_frees_every_slot_a_pull_request_holds(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(2, 42), slot_machine(5, 42), slot_machine(6, 7))

    result = run(fly, "release", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert [m["name"] for m in fly.machines()] == ["template", "preview-06"]


@pytest.mark.parametrize("args", [["claim", "--pr", "42"], ["deploy", "--pr", "42", "--commit", COMMIT]])
def test_claim_and_deploy_keep_the_lower_of_two_slots_and_free_the_other(fly: Fly, args: list[str]) -> None:
    fly.add(DB_APP, "machines", slot_machine(5, 42), slot_machine(2, 42))
    fly.add("openantiquity-preview-05", "machines", machine("web", machine_id="w5"))

    result = run(fly, *args)

    assert result.returncode == 0, result.stderr
    assert [m["name"] for m in fly.machines()] == ["template", "preview-02"]
    assert fly.machines("openantiquity-preview-05") == []
    if args[0] == "deploy":
        assert flag(made(fly, "deploy")[0], "--app") == ["openantiquity-preview-02"]


# The guard on apps


def load_script() -> Any:
    spec = importlib.util.spec_from_file_location("fly_previews", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["fly_previews"] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "command",
    [
        ["fly", "machine", "destroy", "x", "--app", "openantiquity", "--force"],
        ["fly", "machine", "list", "--app", "openantiquity-jobs", "--json"],
        ["fly", "machine", "list", "--json"],
        ["fly", "apps", "destroy", "openantiquity-preview-01", "--app", "openantiquity-preview-01"],
        # `app` is an alias of `apps`.
        ["fly", "app", "destroy", "openantiquity-preview-01", "--app", "openantiquity-preview-01"],
    ],
)
def test_no_command_reaches_an_app_outside_the_eleven_or_acts_on_an_app_itself(command: list[str]) -> None:
    script = load_script()
    fly = script.Fly(script.Settings.read(), dry_run=True)

    with pytest.raises(SystemExit):
        fly._app_of(command)


# A `fly ssh console` that hangs


def claim_in_process(fly: Fly, monkeypatch: pytest.MonkeyPatch, *args: str) -> Any:
    """Run `claim` in this process, with a one-second limit on each call into a database."""
    script = load_script()
    monkeypatch.setattr(script, "SSH_TIMEOUT_S", 1)
    monkeypatch.setenv("PATH", f"{fly.bin}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_FLY_STATE", str(fly.state_path))
    monkeypatch.setenv("FAKE_FLY_LOG", str(fly.log))
    return script.main(["claim", "--pr", "42", *args])


def test_a_hung_pg_isready_counts_as_not_ready(fly: Fly, monkeypatch: pytest.MonkeyPatch) -> None:
    fly.update(hang_on="pg_isready")

    with pytest.raises(SystemExit, match="pg_isready"):
        claim_in_process(fly, monkeypatch, "--wait", "2")

    assert len(made(fly, "ssh", "console")) >= 2
    assert drops(fly) == []


def test_a_hung_drop_fails_the_claim_and_says_so(fly: Fly, monkeypatch: pytest.MonkeyPatch) -> None:
    fly.update(hang_on="DROP")

    with pytest.raises(SystemExit, match="timed out"):
        claim_in_process(fly, monkeypatch)


# A template that is running


def test_the_longest_claim_and_deploy_fit_in_the_workflow_s_job() -> None:
    """A job that runs out of time is cancelled, and its comment step never runs."""
    workflow = (REPO_ROOT / ".github" / "workflows" / "preview.yml").read_text()
    (job_minutes,) = re.findall(r"^    timeout-minutes: (\d+)$", workflow, re.MULTILINE)
    script = load_script()
    deploy = script.deploy_command(script.Settings.read(), "01", "42", COMMIT)
    (deploy_wait,) = flag(deploy, "--wait-timeout")
    assert deploy_wait.endswith("m")
    database = SETTINGS["database"]
    # A copy took nineteen minutes on 2026-12-05, so a claim must outwait one.
    assert database["template_wait_s"] > 19 * 60
    # Ten minutes for the remote build, the drops and the rest.
    worst = database["template_wait_s"] + database["ready_wait_s"] + int(deploy_wait[:-1]) * 60 + 10 * 60
    assert worst <= int(job_minutes) * 60


def claim_waiting(
    fly: Fly, monkeypatch: pytest.MonkeyPatch, template_wait_s: int = 1500, pr: str = "42"
) -> int:
    """Run `claim` in this process, asking for the template's state every 0.05 s."""
    script = load_script()
    monkeypatch.setattr(script, "TEMPLATE_POLL_S", 0.05)
    settings = dataclasses.replace(script.Settings.read(), template_wait_s=template_wait_s)
    monkeypatch.setattr(script.Settings, "read", lambda *_: settings)
    monkeypatch.setenv("PATH", f"{fly.bin}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_FLY_STATE", str(fly.state_path))
    monkeypatch.setenv("FAKE_FLY_LOG", str(fly.log))
    return script.main(["claim", "--pr", pr])


def machine_lists(fly: Fly) -> list[int]:
    """Where in the calls each listing of the database app's machines falls."""
    return [
        i
        for i, c in enumerate(fly.commands())
        if c[:2] == ["machine", "list"] and flag(c, "--app") == [DB_APP]
    ]


def test_a_claim_forks_only_once_the_template_has_stopped(
    fly: Fly, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fly.template_state("started")
    fly.update(template_stops_after=4)

    assert claim_waiting(fly, monkeypatch) == 0

    commands = fly.commands()
    fork = commands.index(made(fly, "volumes", "fork")[0])
    # The fifth listing is the first to show the template stopped, and the fork comes after it.
    assert len([i for i in machine_lists(fly) if i < fork]) == 5
    assert len(made(fly, "machine", "run")) == 1
    out, err = capsys.readouterr()
    # The workflow reads the slot from standard output, so it holds nothing else.
    assert out == "01\n"
    assert err.count("waiting for the nightly copy") == 1


def test_a_template_that_never_stops_fails_the_claim_having_made_nothing(
    fly: Fly, monkeypatch: pytest.MonkeyPatch
) -> None:
    fly.template_state("started")

    with pytest.raises(SystemExit) as stop:
        claim_waiting(fly, monkeypatch, template_wait_s=1)

    assert stop.value.code not in (0, None, ALL_TAKEN)
    message = str(stop.value.code)
    assert "template" in message
    assert "still started after 1 s" in message
    # What a person reading the failed run can do.
    assert "run this job again" in message
    assert '"Template check"' in message
    assert "uv run infra/fly_snapshot.py age" in message
    assert '"The nightly copy"' in message
    assert made(fly, "volumes", "fork") == []
    assert made(fly, "machine", "run") == []
    assert [m["name"] for m in fly.machines()] == ["template"]
    assert len(machine_lists(fly)) > 2


def test_a_pull_request_that_holds_a_slot_does_not_wait_for_the_template(fly: Fly) -> None:
    fly.template_state("started")
    fly.add(DB_APP, "machines", slot_machine(4, 42))

    result = run(fly, "claim", "--pr", "42")

    assert result.returncode == 0, result.stderr
    assert result.stdout == "04\n"
    assert "waiting" not in result.stderr
    assert made(fly, "volumes", "fork") == []


@pytest.mark.parametrize("templates", [0, 2])
def test_a_claim_with_no_template_machine_or_two_makes_nothing(fly: Fly, templates: int) -> None:
    state = fly.read()
    state["apps"][DB_APP]["machines"] = [
        machine("template", machine_id=f"id-template-{n}", state="stopped") for n in range(templates)
    ]
    fly.write(state)

    result = run(fly, "claim", "--pr", "42")

    assert result.returncode not in (0, ALL_TAKEN)
    assert f"{templates} machines named template" in result.stderr
    assert made(fly, "volumes", "fork") == []
    assert made(fly, "machine", "run") == []


@pytest.mark.parametrize("state", ["created", "starting", "stopping", "suspended", "replacing"])
def test_a_template_in_any_state_but_stopped_is_waited_for(
    fly: Fly, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    fly.template_state(state)

    with pytest.raises(SystemExit, match=f"still {state}"):
        claim_waiting(fly, monkeypatch, template_wait_s=0)

    assert made(fly, "volumes", "fork") == []
    assert made(fly, "machine", "run") == []


def test_the_template_is_read_again_before_a_second_slot_is_tried(
    fly: Fly, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Slot 01 is lost to another pull request, and a copy wakes the template meanwhile.
    fly.update(taken=["preview-01"], wake_template_on_fork=3)

    assert claim_waiting(fly, monkeypatch) == 0

    first, second = (fly.commands().index(c) for c in made(fly, "volumes", "fork"))
    # Three listings show it running, and the fourth, stopped, comes before the second fork.
    assert len([i for i in machine_lists(fly) if first < i < second]) == 4


def test_one_template_wait_covers_every_slot_tried(fly: Fly, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [0.0]

    def sleep(seconds: float) -> None:
        clock[0] += seconds

    fake_time = types.SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep)
    script = load_script()
    monkeypatch.setattr(script, "time", fake_time)
    settings = dataclasses.replace(script.Settings.read(), template_wait_s=100)
    monkeypatch.setattr(script.Settings, "read", lambda *_: settings)
    monkeypatch.setenv("PATH", f"{fly.bin}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_FLY_STATE", str(fly.state_path))
    monkeypatch.setenv("FAKE_FLY_LOG", str(fly.log))
    # The template runs for about half the wait, stops, and is woken for good after the first fork.
    fly.template_state("started")
    fly.update(taken=["preview-01"], template_stops_after=10, wake_template_on_fork=10_000)

    with pytest.raises(SystemExit, match="still started"):
        script.main(["claim", "--pr", "42"])

    (fork,) = (fly.commands().index(c) for c in made(fly, "volumes", "fork"))
    assert clock[0] <= 100
    # About half the wait was left after the first fork, at one reading every five seconds.
    assert len([i for i in machine_lists(fly) if i > fork]) <= 12


def test_a_database_replaying_its_log_says_so_and_how_to_get_a_clean_one(fly: Fly) -> None:
    fly.add(DB_APP, "machines", slot_machine(2, 42))
    fly.update(recovering=True)

    result = run(fly, "claim", "--pr", "42", "--wait", "0")

    assert result.returncode not in (0, ALL_TAKEN)
    assert "starts up, shuts down or replays its log" in result.stderr
    assert "running when it was forked" not in result.stderr
    assert f"fly logs --app {DB_APP} --machine id-preview-02" in result.stderr
    assert "hours" in result.stderr
    assert "release --pr 42" in result.stderr
    assert [m["name"] for m in fly.machines()] == ["template", "preview-02"]
