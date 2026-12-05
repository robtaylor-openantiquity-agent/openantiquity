"""`infra/fly_snapshot.py` keeps the nightly copy's machine and reads the template's age.

The script is run for real, with the repository's own infra/fly/snapshot.toml,
against a stand-in `fly` that records what it was called with and the token
it was given.
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "infra" / "fly_snapshot.py"
COPY_SCRIPT = REPO_ROOT / "infra" / "fly" / "snapshot.sh"
SETTINGS = tomllib.loads((REPO_ROOT / "infra" / "fly" / "snapshot.toml").read_text())
APP = "openantiquity-snapshot"
TEMPLATE_APP = "openantiquity-previews-db"
IMAGE = "postgis/postgis:17-3.6@sha256:5d4c5c5d10b415bec52b0b9cea1ae93ace3a451ff10ab8f8974988e336274452"
TOKEN = "FlyV1 fm2_not-a-real-token-for-previews"

FAKE_FLY = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_FLY_LOG"], "a") as out:
    out.write(json.dumps({"args": args, "token": os.environ.get("FLY_API_TOKEN")}) + "\\n")
if args[:2] == ["machine", "list"] and os.environ.get("FAKE_FLY_FAIL") != "list":
    app = args[args.index("--app") + 1]
    print(os.environ.get("FAKE_FLY_MACHINES_" + app.replace("-", "_"), "[]"))
    sys.exit(0)
if args[:2] == ["ssh", "console"]:
    print(os.environ.get("FAKE_FLY_SSH", ""))
if args[1:2] == [os.environ.get("FAKE_FLY_FAIL")]:
    print("Error: it failed", file=sys.stderr)
    sys.exit(1)
sys.exit(int(os.environ.get("FAKE_FLY_STATUS", "0")))
"""


@pytest.fixture
def fly(tmp_path: Path) -> dict[str, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stand_in = bin_dir / "fly"
    stand_in.write_text(FAKE_FLY)
    stand_in.chmod(stand_in.stat().st_mode | stat.S_IXUSR)
    return {"bin": bin_dir, "log": tmp_path / "fly.jsonl"}


def run(fly: dict[str, Path], *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    environ = {
        key: value for key, value in os.environ.items() if key not in ("FLY_API_TOKEN", "FLY_ACCESS_TOKEN")
    }
    environ.pop("FLY_TOKEN_PREVIEWS_DB", None)
    environ |= {
        "PATH": f"{fly['bin']}{os.pathsep}{os.environ['PATH']}",
        "FAKE_FLY_LOG": str(fly["log"]),
        **env,
    }
    command = [sys.executable, str(SCRIPT), *args]
    return subprocess.run(command, env=environ, capture_output=True, text=True, timeout=60, check=False)


def logged(fly: dict[str, Path]) -> list[dict[str, Any]]:
    if not fly["log"].exists():
        return []
    return [json.loads(line) for line in fly["log"].read_text().splitlines()]


def calls(fly: dict[str, Path]) -> list[list[str]]:
    return [entry["args"] for entry in logged(fly)]


def flag(call: list[str], name: str) -> list[str]:
    return [call[i + 1] for i, arg in enumerate(call) if arg == name]


def machines(app: str, *entries: dict[str, Any]) -> dict[str, str]:
    return {"FAKE_FLY_MACHINES_" + app.replace("-", "_"): json.dumps(list(entries))}


def command_of(call: list[str]) -> list[str]:
    separator = call.index("--")
    assert call[separator - 1] == IMAGE
    return call[separator + 1 :]


def test_the_settings_pin_the_postgis_image_by_its_digest() -> None:
    assert SETTINGS["image"] == IMAGE
    assert SETTINGS["app"] == APP
    assert SETTINGS["template"]["app"] == TEMPLATE_APP


def test_schedule_makes_the_daily_copy_machine_when_there_is_none(fly: dict[str, Path]) -> None:
    result = run(fly, "schedule")

    assert result.returncode == 0, result.stderr
    assert [call[:2] for call in calls(fly)] == [["machine", "list"], ["machine", "run"]]
    call = calls(fly)[1]
    assert flag(call, "--app") == [APP]
    assert flag(call, "--region") == ["lhr"]
    assert flag(call, "--name") == ["copy"]
    assert flag(call, "--schedule") == ["daily"]
    assert flag(call, "--restart") == ["no"]
    assert "--rm" not in call
    assert flag(call, "--vm-size") == ["performance-1x"]
    assert flag(call, "--rootfs-size") == ["12"]
    assert flag(call, "--file-local") == [f"/snapshot/snapshot.sh={COPY_SCRIPT}"]
    assert f"TEMPLATE_HOST=template.process.{TEMPLATE_APP}.internal" in flag(call, "--env")
    assert command_of(call) == ["timeout", "--kill-after=2m", "3h", "bash", "/snapshot/snapshot.sh"]


def test_schedule_updates_the_machine_there_is_and_starts_it_once(fly: dict[str, Path]) -> None:
    listing = machines(
        APP,
        {"id": "e784079b449483", "name": "copy", "state": "stopped"},
        {"id": "148ed193b95e89", "name": "other", "state": "started"},
    )

    result = run(fly, "schedule", **listing)

    assert result.returncode == 0, result.stderr
    made = calls(fly)
    assert [call[:3] for call in made[1:]] == [
        ["machine", "update", "e784079b449483"],
        ["machine", "start", "e784079b449483"],
    ]
    update = made[1]
    assert flag(update, "--app") == [APP]
    assert flag(update, "--image") == [IMAGE]
    assert flag(update, "--schedule") == ["daily"]
    assert flag(update, "--file-local") == [f"/snapshot/snapshot.sh={COPY_SCRIPT}"]
    assert {"--skip-start", "--yes"} <= set(update)
    assert flag(made[2], "--app") == [APP]


def test_schedule_doesnt_start_the_machine_when_its_update_failed(fly: dict[str, Path]) -> None:
    listing = machines(APP, {"id": "e784079b449483", "name": "copy", "state": "stopped"})

    result = run(fly, "schedule", FAKE_FLY_FAIL="update", **listing)

    assert result.returncode != 0
    assert [call[:2] for call in calls(fly)] == [["machine", "list"], ["machine", "update"]]


@pytest.mark.parametrize("state", ["started", "starting", None])
def test_schedule_leaves_a_running_copy_alone(fly: dict[str, Path], state: str | None) -> None:
    # Updating a started machine stops it, which would cut a copy short.
    entry: dict[str, Any] = {"id": "e784079b449483", "name": "copy"}
    if state is not None:
        entry["state"] = state

    result = run(fly, "schedule", **machines(APP, entry))

    assert result.returncode != 0
    assert "Run this again once" in result.stderr
    assert [call[:2] for call in calls(fly)] == [["machine", "list"]]


def test_schedule_refuses_to_guess_between_two_copy_machines(fly: dict[str, Path]) -> None:
    listing = machines(
        APP, {"ID": "e784079b449483", "Name": "copy"}, {"ID": "148ed193b95e89", "Name": "copy"}
    )

    result = run(fly, "schedule", **listing)

    assert result.returncode != 0
    assert "2 machines named copy" in result.stderr


def test_run_starts_a_copy_now_that_is_removed_when_it_exits(fly: dict[str, Path]) -> None:
    result = run(fly, "run", **machines(APP, {"id": "e784079b449483", "name": "copy", "state": "stopped"}))

    assert result.returncode == 0, result.stderr
    call = calls(fly)[-1]
    assert call[:2] == ["machine", "run"]
    assert "--rm" in call
    assert flag(call, "--restart") == ["no"]
    assert flag(call, "--schedule") == []
    assert flag(call, "--file-local") == [f"/snapshot/snapshot.sh={COPY_SCRIPT}"]
    assert command_of(call) == ["timeout", "--kill-after=2m", "3h", "bash", "/snapshot/snapshot.sh"]


def test_run_refuses_while_another_copy_runs(fly: dict[str, Path]) -> None:
    # Two copies at once would each drop the other's `incoming`.
    result = run(fly, "run", **machines(APP, {"id": "e784079b449483", "name": "copy", "state": "started"}))

    assert result.returncode != 0
    assert [call[:2] for call in calls(fly)] == [["machine", "list"]]


@pytest.mark.parametrize("job", ["schedule", "run", "age"])
def test_dry_run_prints_the_commands_and_asks_fly_nothing(fly: dict[str, Path], job: str) -> None:
    result = run(fly, "--dry-run", job, FLY_TOKEN_PREVIEWS_DB=TOKEN)

    assert result.returncode == 0, result.stderr
    assert calls(fly) == []
    assert "fly " in result.stdout
    assert TOKEN not in result.stdout + result.stderr


def stamped(hours_ago: float) -> str:
    when = datetime.now(UTC) - timedelta(hours=hours_ago)
    return "dumped " + when.strftime("%Y-%m-%dT%H:%M:%SZ")


TEMPLATE = machines(TEMPLATE_APP, {"id": "d8d9e17a2c1e48", "name": "template", "state": "started"})


def test_age_reads_the_stamp_on_site_through_the_template_machine(fly: dict[str, Path]) -> None:
    result = run(fly, "age", FAKE_FLY_SSH=stamped(5), **TEMPLATE)

    assert result.returncode == 0, result.stderr
    ssh = calls(fly)[-1]
    assert ssh[:2] == ["ssh", "console"]
    assert flag(ssh, "--app") == [TEMPLATE_APP]
    assert flag(ssh, "--machine") == ["d8d9e17a2c1e48"]
    query = flag(ssh, "-C")[0]
    assert "psql" in query
    assert "-d site" in query
    # Quoting through `fly ssh console -C` is fragile, so the SQL has no single quotes.
    assert "'" not in query
    assert re.search(r"\b5(\.0)? hours\b", result.stdout)


def test_age_passes_when_the_copy_is_younger_than_the_limit(fly: dict[str, Path]) -> None:
    result = run(fly, "age", "--max-hours", "48", FAKE_FLY_SSH=stamped(30), **TEMPLATE)

    assert result.returncode == 0, result.stdout + result.stderr


def test_age_fails_when_the_copy_is_older_than_the_limit(fly: dict[str, Path]) -> None:
    result = run(fly, "age", "--max-hours", "48", FAKE_FLY_SSH=stamped(50), **TEMPLATE)

    assert result.returncode == 1
    assert "older than 48 hours" in result.stdout


@pytest.mark.parametrize("said", ["", "dumped yesterday", "dumped 2026-13-45T99:00:00Z"])
def test_age_fails_when_the_stamp_is_missing_or_unreadable(fly: dict[str, Path], said: str) -> None:
    result = run(fly, "age", "--max-hours", "48", FAKE_FLY_SSH=said, **TEMPLATE)

    assert result.returncode == 1
    assert "stamp" in result.stdout


def test_age_fails_apart_when_fly_cant_be_asked(fly: dict[str, Path]) -> None:
    result = run(fly, "age", "--max-hours", "48", FAKE_FLY_FAIL="console", **TEMPLATE)

    assert result.returncode == 2


def test_age_fails_apart_when_there_is_no_template_machine(fly: dict[str, Path]) -> None:
    result = run(fly, "age", "--max-hours", "48")

    assert result.returncode == 2
    assert [call[:2] for call in calls(fly)] == [["machine", "list"]]


def test_age_gives_fly_the_previews_token_and_never_shows_it(fly: dict[str, Path]) -> None:
    result = run(fly, "age", FAKE_FLY_SSH=stamped(1), FLY_TOKEN_PREVIEWS_DB=TOKEN, **TEMPLATE)

    assert result.returncode == 0, result.stderr
    assert [entry["token"] for entry in logged(fly)] == [TOKEN, TOKEN]
    assert not [call for call in calls(fly) if any(TOKEN in arg for arg in call)]
    assert TOKEN not in result.stdout + result.stderr


def test_age_uses_the_caller_s_own_login_without_the_token(fly: dict[str, Path]) -> None:
    result = run(fly, "age", FAKE_FLY_SSH=stamped(1), **TEMPLATE)

    assert result.returncode == 0, result.stderr
    assert [entry["token"] for entry in logged(fly)] == [None, None]


@pytest.mark.parametrize("job", ["schedule", "run"])
def test_the_copy_app_is_driven_with_the_caller_s_login_not_the_previews_token(
    fly: dict[str, Path], job: str
) -> None:
    # GitHub holds no token for the copy app, and the previews' token isn't one.
    run(fly, job, FLY_TOKEN_PREVIEWS_DB=TOKEN)

    assert logged(fly)
    assert {entry["token"] for entry in logged(fly)} == {None}


def test_fly_s_exit_status_is_passed_on(fly: dict[str, Path]) -> None:
    result = run(fly, "run", FAKE_FLY_STATUS="3")

    assert result.returncode == 3
