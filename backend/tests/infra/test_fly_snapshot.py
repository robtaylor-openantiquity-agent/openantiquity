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
    remote = args[args.index("-C") + 1]
    if remote.startswith("pg_isready"):
        if os.environ.get("FAKE_FLY_NEVER_READY"):
            print("Error: ssh shell: Process exited with status 2", file=sys.stderr)
            sys.exit(1)
        sys.exit(0)
    if os.environ.get("FAKE_FLY_FAIL") != "console":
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


COMMAND = ["timeout", "--kill-after=2m", "90m", "bash", "/snapshot/snapshot.sh"]


def test_the_settings_pin_the_postgis_image_by_its_digest() -> None:
    assert SETTINGS["image"] == IMAGE
    assert SETTINGS["app"] == APP
    assert SETTINGS["template"]["app"] == TEMPLATE_APP


def test_age_looks_for_the_lock_the_copy_takes() -> None:
    script = COPY_SCRIPT.read_text()
    key = re.search(r"^LOCK_KEY=(\d+)$", script, re.MULTILINE)
    assert key is not None
    assert SETTINGS["template"]["lock_key"] == int(key.group(1))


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
    env = flag(call, "--env")
    assert f"TEMPLATE_HOST=template.process.{TEMPLATE_APP}.internal" in env
    assert f"TEMPLATE_WAKE={TEMPLATE_APP}.flycast" in env
    assert command_of(call) == COMMAND


def test_schedule_updates_the_machine_there_is_and_starts_it_once(fly: dict[str, Path]) -> None:
    listing = machines(APP, {"id": "e784079b449483", "name": "copy", "state": "stopped"})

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
    # A new time limit takes effect.
    assert flag(update, "--command") == [" ".join(COMMAND)]
    assert {"--skip-start", "--yes"} <= set(update)
    assert flag(made[2], "--app") == [APP]


def test_schedule_doesnt_start_the_machine_when_its_update_failed(fly: dict[str, Path]) -> None:
    listing = machines(APP, {"id": "e784079b449483", "name": "copy", "state": "stopped"})

    result = run(fly, "schedule", FAKE_FLY_FAIL="update", **listing)

    assert result.returncode != 0
    assert [call[:2] for call in calls(fly)] == [["machine", "list"], ["machine", "update"]]


@pytest.mark.parametrize(
    ("name", "state"),
    [
        ("copy", "started"),
        ("copy", "starting"),
        ("copy", None),
        ("copy-by-hand", "started"),
        ("x", "started"),
    ],
)
def test_schedule_refuses_while_any_copy_runs(fly: dict[str, Path], name: str, state: str | None) -> None:
    # Updating a started machine stops it, and a copy by hand would meet the scheduled one.
    entry: dict[str, Any] = {"id": "148ed193b95e89", "name": name}
    if state is not None:
        entry["state"] = state
    others = [] if name == "copy" else [{"id": "e784079b449483", "name": "copy", "state": "stopped"}]

    result = run(fly, "schedule", **machines(APP, entry, *others))

    assert result.returncode != 0
    assert "Run this again once" in result.stderr
    assert [call[:2] for call in calls(fly)] == [["machine", "list"]]


def test_schedule_refuses_to_guess_between_two_copy_machines(fly: dict[str, Path]) -> None:
    listing = machines(
        APP,
        {"ID": "e784079b449483", "Name": "copy", "State": "stopped"},
        {"ID": "148ed193b95e89", "Name": "copy", "State": "stopped"},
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
    assert command_of(call) == COMMAND


def test_run_refuses_while_another_copy_runs(fly: dict[str, Path]) -> None:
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


def stamped(hours_ago: float, *, incoming: bool = False, copying: int = 0) -> str:
    """What the template says when asked for its stamp, its `incoming` and the copy's lock."""
    when = datetime.now(UTC) - timedelta(hours=hours_ago)
    lines = ["site=dumped " + when.strftime("%Y-%m-%dT%H:%M:%SZ")]
    if incoming:
        lines.append("incoming=")
    return "\n".join([*lines, f"copying={copying}"])


TEMPLATE_ID = "d8d9e17a2c1e48"
# The template's machine sleeps between uses.
TEMPLATE = machines(TEMPLATE_APP, {"id": TEMPLATE_ID, "name": "template", "state": "stopped"})


def steps(fly: dict[str, Path]) -> list[list[str]]:
    """What `age` did, by kind: a list, a start, a readiness check, a query, a stop."""
    named = []
    for call in calls(fly):
        if call[:2] == ["ssh", "console"]:
            named.append(["ssh", flag(call, "-C")[0].split()[0]])
        else:
            named.append(call[:2])
    return named


def test_age_wakes_the_template_reads_the_stamp_and_puts_it_back_to_sleep(fly: dict[str, Path]) -> None:
    result = run(fly, "age", FAKE_FLY_SSH=stamped(5), **TEMPLATE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert steps(fly) == [
        ["machine", "list"],
        ["machine", "start"],
        ["ssh", "pg_isready"],
        ["ssh", "psql"],
        ["machine", "stop"],
    ]
    for call in calls(fly)[1:]:
        assert flag(call, "--app") == [TEMPLATE_APP]
    assert calls(fly)[1][2] == TEMPLATE_ID
    assert calls(fly)[-1][2] == TEMPLATE_ID
    ssh = calls(fly)[3]
    assert flag(ssh, "--machine") == [TEMPLATE_ID]
    assert "-d postgres" in flag(ssh, "-C")[0]
    assert re.search(r"\b5(\.0)? hours\b", result.stdout)


def test_age_doesn_t_start_a_template_that_is_already_running(fly: dict[str, Path]) -> None:
    running = machines(TEMPLATE_APP, {"id": TEMPLATE_ID, "name": "template", "state": "started"})

    result = run(fly, "age", FAKE_FLY_SSH=stamped(5), **running)

    assert result.returncode == 0, result.stdout + result.stderr
    assert ["machine", "start"] not in steps(fly)
    # A fork needs the volume, not the machine, so it is stopped all the same.
    assert steps(fly)[-1] == ["machine", "stop"]


def test_age_leaves_the_template_running_while_a_copy_holds_its_lock(fly: dict[str, Path]) -> None:
    result = run(fly, "age", FAKE_FLY_SSH=stamped(5, copying=1), **TEMPLATE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert ["machine", "stop"] not in steps(fly)


def test_age_stops_the_template_when_a_dead_copy_left_incoming(fly: dict[str, Path]) -> None:
    # A copy killed outright leaves `incoming` and no lock.
    result = run(fly, "age", FAKE_FLY_SSH=stamped(5, incoming=True), **TEMPLATE)

    assert result.returncode == 0, result.stdout + result.stderr
    assert steps(fly)[-1] == ["machine", "stop"]


def load_script() -> Any:
    import importlib.util

    spec = importlib.util.spec_from_file_location("infra_fly_snapshot", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('app = "openantiquity-snapshot"', 'app = "openantiquity"'),
        ('app = "openantiquity-previews-db"', 'app = "openantiquity-jobs"'),
    ],
)
def test_the_settings_must_name_the_two_apps_the_script_is_for(tmp_path: Path, old: str, new: str) -> None:
    text = (REPO_ROOT / "infra" / "fly" / "snapshot.toml").read_text()
    assert old in text
    changed = tmp_path / "snapshot.toml"
    changed.write_text(text.replace(old, new))

    with pytest.raises(AssertionError):
        load_script().Settings.read(changed)


def test_age_passes_when_the_copy_is_younger_than_the_limit(fly: dict[str, Path]) -> None:
    result = run(fly, "age", "--max-hours", "48", FAKE_FLY_SSH=stamped(30), **TEMPLATE)

    assert result.returncode == 0, result.stdout + result.stderr


def test_age_fails_when_the_copy_is_older_than_the_limit(fly: dict[str, Path]) -> None:
    result = run(fly, "age", "--max-hours", "48", FAKE_FLY_SSH=stamped(50), **TEMPLATE)

    assert result.returncode == 1
    assert "older than 48 hours" in result.stdout


@pytest.mark.parametrize(
    "said",
    [
        "copying=0",
        "site=\ncopying=0",
        "site=dumped yesterday\ncopying=0",
        "site=dumped 2026-13-45T99:00:00Z\ncopying=0",
        stamped(-2),
    ],
    ids=["no site", "no stamp", "not a time", "not a date", "in the future"],
)
def test_age_fails_when_the_stamp_is_missing_or_unreadable(fly: dict[str, Path], said: str) -> None:
    result = run(fly, "age", "--max-hours", "48", FAKE_FLY_SSH=said, **TEMPLATE)

    assert result.returncode == 1
    assert "stamp" in result.stdout
    assert ["machine", "stop"] in steps(fly)


def test_a_stamp_a_little_ahead_of_this_clock_is_fresh(fly: dict[str, Path]) -> None:
    result = run(fly, "age", "--max-hours", "48", FAKE_FLY_SSH=stamped(-0.25), **TEMPLATE)

    assert result.returncode == 0, result.stdout + result.stderr


def test_age_fails_apart_when_fly_cant_be_asked(fly: dict[str, Path]) -> None:
    result = run(fly, "age", "--max-hours", "48", FAKE_FLY_FAIL="console", **TEMPLATE)

    assert result.returncode == 2
    # It started the template, so it stops it again.
    assert steps(fly)[-1] == ["machine", "stop"]


def test_age_fails_apart_when_the_template_never_answers(fly: dict[str, Path]) -> None:
    result = run(fly, "age", "--max-hours", "48", "--ready-within", "1", FAKE_FLY_NEVER_READY="1", **TEMPLATE)

    assert result.returncode == 2
    assert ["ssh", "psql"] not in steps(fly)
    assert steps(fly)[-1] == ["machine", "stop"]


def test_age_fails_apart_when_there_is_no_template_machine(fly: dict[str, Path]) -> None:
    result = run(fly, "age", "--max-hours", "48")

    assert result.returncode == 2
    assert [call[:2] for call in calls(fly)] == [["machine", "list"]]


def test_age_fails_apart_when_the_template_won_t_stop(fly: dict[str, Path]) -> None:
    result = run(fly, "age", "--max-hours", "48", FAKE_FLY_SSH=stamped(5), FAKE_FLY_FAIL="stop", **TEMPLATE)

    assert result.returncode == 2
    assert "stop" in result.stderr


def test_a_crash_isn_t_read_as_a_stale_template(fly: dict[str, Path], tmp_path: Path) -> None:
    # No `fly` on the path at all.
    empty = tmp_path / "empty"
    empty.mkdir()

    result = run(fly, "age", "--max-hours", "48", PATH=str(empty))

    assert result.returncode == 2


def test_age_gives_fly_the_previews_token_and_never_shows_it(fly: dict[str, Path]) -> None:
    result = run(fly, "age", FAKE_FLY_SSH=stamped(1), FLY_TOKEN_PREVIEWS_DB=TOKEN, **TEMPLATE)

    assert result.returncode == 0, result.stderr
    assert len(logged(fly)) == 5
    assert {entry["token"] for entry in logged(fly)} == {TOKEN}
    assert not [call for call in calls(fly) if any(TOKEN in arg for arg in call)]
    assert TOKEN not in result.stdout + result.stderr


def test_age_uses_the_caller_s_own_login_without_the_token(fly: dict[str, Path]) -> None:
    result = run(fly, "age", FAKE_FLY_SSH=stamped(1), **TEMPLATE)

    assert result.returncode == 0, result.stderr
    assert {entry["token"] for entry in logged(fly)} == {None}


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
