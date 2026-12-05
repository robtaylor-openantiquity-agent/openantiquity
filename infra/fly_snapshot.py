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
(`--schedule daily`, which gives no choice of hour). It refuses while `copy`
runs, because updating a machine stops it. After an update it starts the
machine once, as infra/fly_jobs.py does for the jobs' hourly machine, so that
runs a copy straight away. `run` refuses while any machine of the copy app
runs: two copies at once would each drop the other's work. Every copy runs
under `timeout`.

`age` reads the stamp the copy leaves on the database `site`, through
`fly ssh console` into the template machine. With `--max-hours N` it exits 1
when the copy is older than that, or has no stamp it can read. It exits 2 when
it can't ask. It runs `fly` with `FLY_TOKEN_PREVIEWS_DB` as `FLY_API_TOKEN`
when that is set, and with the caller's own login otherwise.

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
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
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
STAMP = re.compile(r"\bdumped (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)")
TOKEN_VARIABLE = "FLY_TOKEN_PREVIEWS_DB"
# The comment on the database psql is connected to. The SQL has no quotes,
# because `fly ssh console -C` splits its command itself.
STAMP_SQL = (
    "SELECT description FROM pg_shdescription s JOIN pg_database d "
    "ON d.oid = s.objoid AND s.classoid = d.tableoid WHERE d.datname = current_database()"
)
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

    @classmethod
    def read(cls, path: Path = SETTINGS) -> Settings:
        data = tomllib.loads(path.read_text())
        env = {str(name): str(value) for name, value in data["env"].items()}
        assert all(not name.startswith("FLY_") for name in env), "Fly reserves FLY_ names"
        assert "@sha256:" in data["image"], "the image is pinned by its digest"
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
    # The command, with its time limit, stays as the machine was made.
    flags += [*settings.machine_flags(), "--skip-start", "--yes"]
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


def ssh_command(settings: Settings, machine: str) -> list[str]:
    """Read the stamp on the template's database, as `postgres` over the machine's own socket."""
    query = f'psql -X -At -d {settings.template_database} -c "{STAMP_SQL}"'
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
        query,
    ]


def fly_env(token: str | None) -> dict[str, str] | None:
    """The environment for `fly`: the caller's own, or with the previews' token as the only one."""
    if token is None:
        return None
    env = {name: value for name, value in os.environ.items() if name != "FLY_ACCESS_TOKEN"}
    return env | {"FLY_API_TOKEN": token}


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


def find_scheduled(settings: Settings) -> str | None:
    """The id of the machine named `copy`, or None when there is none. Refuses while it runs."""
    try:
        entry = named(list_machines(settings.app), SCHEDULED_NAME, settings.app)
    except AskError as exc:
        raise SystemExit(str(exc)) from exc
    if entry is None:
        return None
    state = _field(entry, "state")
    if state not in IDLE_STATES:
        # Updating a started machine stops it, which would cut a copy short.
        raise SystemExit(
            f"The machine {SCHEDULED_NAME} is {state or 'in a state fly did not report'}. Run this again "
            f"once `fly machine list --app {settings.app}` shows it stopped."
        )
    return str(_field(entry, "id"))


def check_none_running(settings: Settings) -> None:
    """Refuse while any machine of the copy app runs: two copies at once would undo each other."""
    try:
        machines = list_machines(settings.app)
    except AskError as exc:
        raise SystemExit(str(exc)) from exc
    running = [str(_field(entry, "name")) for entry in machines if _field(entry, "state") not in IDLE_STATES]
    if running:
        raise SystemExit(
            f"{', '.join(running)} in {settings.app} is running or in a state fly did not report. "
            f"Run this again once `fly machine list --app {settings.app}` shows nothing running."
        )


def stamp_of(said: str) -> datetime | None:
    """The time of the dump in what psql printed, or None when there is no stamp to read."""
    found = STAMP.search(said)
    if found is None:
        return None
    try:
        return datetime.strptime(found.group(1), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


def age(settings: Settings, max_hours: float | None, token: str | None) -> int:
    """Say when the template was copied and how long ago, and give FRESH or STALE.

    Raises AskError when Fly can't be asked."""
    env = fly_env(token)
    template = named(
        list_machines(settings.template_app, env), settings.template_machine, settings.template_app
    )
    if template is None:
        raise AskError(f"{settings.template_app} has no machine named {settings.template_machine}.")
    asked = subprocess.run(
        ssh_command(settings, str(_field(template, "id"))),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if asked.returncode != 0:
        raise AskError(f"fly ssh console into {settings.template_machine} failed: {asked.stderr.strip()}")
    stamp = stamp_of(asked.stdout)
    if stamp is None:
        said = asked.stdout.strip()[:200] or "nothing"
        print(
            f"The database {settings.template_database} on the template has no stamp that can be read, "
            f"so its age isn't known. Asked for its comment, it gave {said!r}."
        )
        return STALE
    hours = (datetime.now(UTC) - stamp).total_seconds() / 3600
    print(
        f"The template was copied from the live database at {stamp:%Y-%m-%d %H:%M} UTC, "
        f"{hours:.1f} hours ago."
    )
    if max_hours is not None and hours > max_hours:
        print(f"That is older than {max_hours:g} hours.")
        return STALE
    return FRESH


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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings.read()
    if args.job == "age":
        token = os.environ.get(TOKEN_VARIABLE) or None
        if args.dry_run:
            listing = ["fly", "machine", "list", "--app", settings.template_app, "--json"]
            for command in (listing, ssh_command(settings, f"<id of {settings.template_machine}>")):
                print(shlex.join(command))
            return 0
        try:
            return age(settings, args.max_hours, token)
        except AskError as exc:
            print(exc, file=sys.stderr)
            return UNKNOWN
    print(f"App: {settings.app}. Image: {settings.image}")
    if args.job == "schedule":
        existing = None if args.dry_run else find_scheduled(settings)
        commands = schedule_commands(settings, existing)
    else:
        if not args.dry_run:
            check_none_running(settings)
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
