#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
# ruff: noqa: T201 - a command-line tool: what it prints is its output
"""Keep the nightly copy of the live database into the previews' template, and read its age.

    uv run infra/fly_snapshot.py [--dry-run] <job>

    schedule                make, or bring up to date, the machine `copy` in the
                            copy app, which Fly starts once a day
    run                     copy now, on a machine removed when it exits
    age [--max-hours N]     when the template was copied, and how long ago

The copy is infra/fly/snapshot.sh, run in the pinned PostGIS image. Fly writes
the script into the machine from this checkout (`--file-local`), so the copy
needs no image of its own, and `schedule` sends the script as it is here:
run it from a checkout of main. Settings come from infra/fly/snapshot.toml;
the copy app's secrets reach the machine without being named.

`schedule` keeps one machine named `copy` that Fly starts daily
(`--schedule daily`, which gives no choice of hour). An update brings its
image, settings, script and command, with the time limit, up to date. After
an update it starts the machine once, as infra/fly_jobs.py does for the jobs'
hourly machine, so that runs a copy straight away. `schedule` and `run` both
refuse while any machine of the copy app is running: updating a machine stops
it, and two copies at once would meet on the template. Every copy runs under
`timeout`.

`age` reads the stamp the copy leaves on the database `site`, through
`fly ssh console` into the template machine. The template sleeps, so `age`
starts it when it is stopped, waits for Postgres, reads the stamp, and stops
it again unless a copy is at work on it. It exits 0 when the copy is fresh,
1 when it is older than `--max-hours` or has no stamp it can read, and 2 for
anything else: Fly couldn't be asked, the template didn't answer or stop, or
the script failed. It runs `fly` with `FLY_TOKEN_PREVIEWS_DB` as
`FLY_API_TOKEN` when that is set, and with the caller's own login otherwise.

`--dry-run` prints the fly commands instead of running them, and asks Fly
nothing. Nothing here reads, prints or passes on a command line a secret.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SETTINGS = HERE / "fly" / "snapshot.toml"
COPY_SCRIPT = HERE / "fly" / "snapshot.sh"
# Where Fly writes the copy script in the machine.
COPY_PATH = "/snapshot/snapshot.sh"
SCHEDULED_NAME = "copy"
BY_HAND_NAME = "copy-by-hand"
# The states in which `fly machine update` interrupts nothing.
IDLE_STATES = frozenset({"created", "stopped", "suspended"})
# What `timeout` is given after its limit, for the copy to drop what it restored.
KILL_AFTER = "2m"
# What snapshot.sh writes with COMMENT ON DATABASE: the dump's time in UTC.
STAMP = re.compile(r"^dumped (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)$")
# A stamp further ahead of this clock than this is no stamp.
CLOCK_SLACK = timedelta(hours=1)
TOKEN_VARIABLE = "FLY_TOKEN_PREVIEWS_DB"
# Seconds between one readiness check and the next.
READY_PAUSE_S = 3
# Exit statuses of `age`.
FRESH, STALE, UNKNOWN = 0, 1, 2


class AskError(Exception):
    """Fly couldn't be asked, so nothing is known about the template."""


@dataclass(frozen=True)
class Settings:
    app: str
    region: str
    image: str
    size: str
    rootfs_gb: int
    time_limit: str
    env: dict[str, str]
    template_app: str
    template_machine: str
    template_database: str
    lock_key: int

    @classmethod
    def read(cls, path: Path = SETTINGS) -> Settings:
        data = tomllib.loads(path.read_text())
        env = {str(name): str(value) for name, value in data["env"].items()}
        assert all(not name.startswith("FLY_") for name in env), "Fly reserves FLY_ names"
        assert "@sha256:" in data["image"], "the image is pinned by its digest"
        assert data["app"] == "openantiquity-snapshot", "the copy runs in its own app"
        assert data["template"]["app"] == "openantiquity-previews-db", "the template is the previews'"
        return cls(
            app=data["app"],
            region=data["region"],
            image=data["image"],
            size=data["machine"]["size"],
            rootfs_gb=int(data["machine"]["rootfs_gb"]),
            time_limit=data["machine"]["time_limit"],
            env=env,
            template_app=data["template"]["app"],
            template_machine=data["template"]["machine"],
            template_database=data["template"]["database"],
            lock_key=int(data["template"]["lock_key"]),
        )

    def command(self) -> list[str]:
        """The copy, under `timeout`, which ends it at the time limit and the machine with it."""
        return ["timeout", f"--kill-after={KILL_AFTER}", self.time_limit, "bash", COPY_PATH]

    def machine_flags(self) -> list[str]:
        """What every copy machine is given: its size, its settings and the copy script."""
        flags = ["--vm-size", self.size, "--rootfs-size", str(self.rootfs_gb)]
        for name, value in self.env.items():
            flags += ["--env", f"{name}={value}"]
        return [*flags, "--file-local", f"{COPY_PATH}={COPY_SCRIPT}"]


def schedule_commands(settings: Settings, existing: str | None) -> list[list[str]]:
    """Make the daily machine, or bring the one there is up to date and start it once."""
    if existing is None:
        flags = ["--app", settings.app, "--region", settings.region, "--name", SCHEDULED_NAME]
        flags += ["--schedule", "daily", "--restart", "no", *settings.machine_flags()]
        return [["fly", "machine", "run", *flags, settings.image, "--", *settings.command()]]
    flags = ["--app", settings.app, "--image", settings.image, "--schedule", "daily", "--restart", "no"]
    # The command, which fly splits as a shell would, so a new time limit takes effect.
    flags += [*settings.machine_flags(), "--command", shlex.join(settings.command())]
    flags += ["--skip-start", "--yes"]
    # The jobs' hourly machine wasn't started by its schedule for two hours
    # after such an update, on 2026-11-12 (infra/fly_jobs.py), so this one is
    # started once as well. That runs a copy.
    return [
        ["fly", "machine", "update", existing, *flags],
        ["fly", "machine", "start", existing, "--app", settings.app],
    ]


def run_command(settings: Settings) -> list[str]:
    """A copy now, on a machine that is removed when it exits and never restarted."""
    flags = ["--app", settings.app, "--region", settings.region, "--name", BY_HAND_NAME]
    flags += ["--rm", "--restart", "no", *settings.machine_flags()]
    return ["fly", "machine", "run", *flags, settings.image, "--", *settings.command()]


def _field(entry: dict[str, Any], name: str) -> Any:
    return next((value for key, value in entry.items() if key.lower() == name), None)


def list_machines(app: str, env: dict[str, str] | None = None) -> list[dict[str, Any]]:
    listed = subprocess.run(
        ["fly", "machine", "list", "--app", app, "--json"],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if listed.returncode != 0:
        raise AskError(f"fly could not list the machines of {app}: {listed.stderr.strip()}")
    try:
        found = json.loads(listed.stdout or "[]")
    except ValueError as exc:
        raise AskError(f"fly's list of the machines of {app} wasn't JSON") from exc
    return [entry for entry in found if isinstance(entry, dict)]


def named(machines: list[dict[str, Any]], name: str, app: str) -> dict[str, Any] | None:
    found = [entry for entry in machines if _field(entry, "name") == name]
    if len(found) > 1:
        raise AskError(f"{app} has {len(found)} machines named {name}. Destroy all but one.")
    return found[0] if found else None


def idle_machines(settings: Settings) -> list[dict[str, Any]]:
    """The copy app's machines. Refuses while any is running: two copies must never meet."""
    try:
        machines = list_machines(settings.app)
    except AskError as exc:
        raise SystemExit(str(exc)) from exc
    running = [
        f"{_field(entry, 'name')} is {_field(entry, 'state') or 'in a state fly did not report'}"
        for entry in machines
        if _field(entry, "state") not in IDLE_STATES
    ]
    if running:
        raise SystemExit(
            f"In {settings.app}, {', '.join(running)}. Run this again once "
            f"`fly machine list --app {settings.app}` shows nothing running."
        )
    return machines


def find_scheduled(settings: Settings) -> str | None:
    """The id of the machine named `copy`, or None when there is none."""
    try:
        entry = named(idle_machines(settings), SCHEDULED_NAME, settings.app)
    except AskError as exc:
        raise SystemExit(str(exc)) from exc
    return None if entry is None else str(_field(entry, "id"))


def fly_env(token: str | None) -> dict[str, str] | None:
    """The environment for `fly`: the caller's own, or with the previews' token as the only one."""
    if token is None:
        return None
    env = {name: value for name, value in os.environ.items() if name != "FLY_ACCESS_TOKEN"}
    return env | {"FLY_API_TOKEN": token}


def ssh_command(settings: Settings, machine: str, remote: str) -> list[str]:
    """Run `remote` in the template machine as `postgres`. fly splits it as a shell would."""
    return [
        "fly",
        "ssh",
        "console",
        "--app",
        settings.template_app,
        "--machine",
        machine,
        "--user",
        "postgres",
        "--quiet",
        "-C",
        remote,
    ]


def query(settings: Settings) -> str:
    """psql over the machine's own socket: the stamp on `site`, and whether a copy holds the lock."""
    sql = (
        "SELECT datname || '=' || coalesce(shobj_description(oid, 'pg_database'), '') FROM pg_database "
        f"WHERE datname = '{settings.template_database}' "
        "UNION ALL SELECT 'copying=' || count(*) FROM pg_locks "
        f"WHERE locktype = 'advisory' AND objid = {settings.lock_key}"
    )
    return f'psql -X -At -d postgres -c "{sql}"'


def fly(command: list[str], env: dict[str, str] | None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, env=env, check=False)


@dataclass(frozen=True)
class Report:
    """What the template said: the comment on `site`, if it has one, and whether a copy is at work."""

    comment: str | None
    copying: bool

    @classmethod
    def parse(cls, said: str, database: str) -> Report:
        found: dict[str, str] = {}
        for line in said.splitlines():
            key, sign, value = line.strip().partition("=")
            if sign:
                found[key] = value
        if "copying" not in found:
            raise AskError(f"The template's answer wasn't the one asked for: {said.strip()[:200]!r}")
        # The lock alone says a copy is at work: a copy killed outright leaves
        # `incoming` behind and holds no lock.
        busy = found["copying"] not in ("", "0")
        return cls(comment=found.get(database), copying=busy)


def stamp_of(comment: str | None, now: datetime) -> datetime | None:
    """The time of the dump, or None when there is no stamp to read or it lies ahead of this clock."""
    found = STAMP.match((comment or "").strip())
    if found is None:
        return None
    try:
        stamp = datetime.strptime(found.group(1), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    return None if stamp > now + CLOCK_SLACK else stamp


def wait_ready(settings: Settings, machine: str, env: dict[str, str] | None, within_s: float) -> None:
    deadline = time.monotonic() + within_s
    while fly(ssh_command(settings, machine, "pg_isready -q"), env).returncode != 0:
        left = deadline - time.monotonic()
        if left <= 0:
            raise AskError(
                f"Postgres on {settings.template_machine} didn't answer within {within_s:g} seconds."
            )
        time.sleep(min(READY_PAUSE_S, left))


def judge(settings: Settings, report: Report, max_hours: float | None) -> int:
    """Say when the template was copied and how long ago, and give FRESH or STALE."""
    now = datetime.now(UTC)
    stamp = stamp_of(report.comment, now)
    if stamp is None:
        print(
            f"The database {settings.template_database} on the template has no stamp that can be read, "
            f"so its age isn't known. Its comment is {report.comment!r}."
        )
        return STALE
    hours = max((now - stamp).total_seconds() / 3600, 0)
    print(
        f"The template was copied from the live database at {stamp:%Y-%m-%d %H:%M} UTC, "
        f"{hours:.1f} hours ago."
    )
    if max_hours is not None and hours > max_hours:
        print(f"That is older than {max_hours:g} hours.")
        return STALE
    return FRESH


def age(settings: Settings, max_hours: float | None, token: str | None, ready_within_s: float) -> int:
    """Wake the template if it sleeps, judge its stamp, and put it back to sleep unless a copy is at work.

    Raises AskError when Fly can't be asked, or the template doesn't answer or stop."""
    env = fly_env(token)
    app = settings.template_app
    template = named(list_machines(app, env), settings.template_machine, app)
    if template is None:
        raise AskError(f"{app} has no machine named {settings.template_machine}.")
    machine = str(_field(template, "id"))
    started_here = _field(template, "state") in IDLE_STATES
    if started_here:
        begun = fly(["fly", "machine", "start", machine, "--app", app], env)
        if begun.returncode != 0:
            raise AskError(f"fly could not start {settings.template_machine}: {begun.stderr.strip()}")
    report: Report | None = None
    try:
        wait_ready(settings, machine, env, ready_within_s)
        asked = fly(ssh_command(settings, machine, query(settings)), env)
        if asked.returncode != 0:
            raise AskError(f"psql in {settings.template_machine} failed: {asked.stderr.strip()}")
        report = Report.parse(asked.stdout, settings.template_database)
        return judge(settings, report, max_hours)
    finally:
        # A copy holding the lock has woken the template and stops it itself.
        # Otherwise it is stopped, whoever started it: a fork needs the volume,
        # not the machine. When the template couldn't be read, it is stopped
        # only if it was asleep before.
        if (report is not None and not report.copying) or (report is None and started_here):
            ended = fly(["fly", "machine", "stop", machine, "--app", app], env)
            if ended.returncode != 0:
                raise AskError(
                    f"fly could not stop {settings.template_machine}, which is left running: "
                    f"{ended.stderr.strip()}"
                )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fly_snapshot.py",
        description="Keep the nightly copy of the live database into the previews' template.",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print the fly commands instead of running them"
    )
    jobs = parser.add_subparsers(dest="job", required=True)
    jobs.add_parser("schedule", help="make or update the daily copy machine")
    jobs.add_parser("run", help="copy now, on a machine removed when it exits")
    asked = jobs.add_parser("age", help="when the template was copied")
    asked.add_argument("--max-hours", type=float, help="exit 1 when the copy is older than this")
    asked.add_argument(
        "--ready-within", type=float, default=120, help="seconds to wait for the template's Postgres"
    )
    return parser


def age_main(args: argparse.Namespace) -> int:
    """`age`: exits 1 only for a stale or unstamped template, and 2 for anything that went wrong."""
    try:
        settings = Settings.read()
        if args.dry_run:
            machine = f"<id of {settings.template_machine}>"
            app = ["--app", settings.template_app]
            for command in (
                ["fly", "machine", "list", *app, "--json"],
                ["fly", "machine", "start", machine, *app],
                ssh_command(settings, machine, "pg_isready -q"),
                ssh_command(settings, machine, query(settings)),
                ["fly", "machine", "stop", machine, *app],
            ):
                print(shlex.join(command))
            return 0
        token = os.environ.get(TOKEN_VARIABLE) or None
        return age(settings, args.max_hours, token, args.ready_within)
    except AskError as exc:
        print(exc, file=sys.stderr)
    except Exception as exc:
        # Whatever it is, it isn't a stale template.
        print(f"The age check failed: {type(exc).__name__}: {exc}", file=sys.stderr)
    return UNKNOWN


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.job == "age":
        return age_main(args)
    settings = Settings.read()
    print(f"App: {settings.app}. Image: {settings.image}")
    if args.job == "schedule":
        existing = None if args.dry_run else find_scheduled(settings)
        commands = schedule_commands(settings, existing)
    else:
        if not args.dry_run:
            idle_machines(settings)
        commands = [run_command(settings)]
    if args.dry_run:
        for command in commands:
            print(shlex.join(command))
        return 0
    for command in commands:
        status = subprocess.run(command, check=False).returncode
        if status != 0:
            # A machine whose update failed isn't started.
            return status
    return 0


if __name__ == "__main__":
    sys.exit(main())
