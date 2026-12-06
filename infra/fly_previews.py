#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
# ruff: noqa: T201 - a command-line tool: what it prints is its output
"""Give a pull request one of the ten preview apps on Fly.io, deploy it there, and give it up.

    uv run infra/fly_previews.py [--dry-run] claim --pr N [--wait SECONDS]
    uv run infra/fly_previews.py [--dry-run] deploy --pr N --commit SHA
    uv run infra/fly_previews.py [--dry-run] release --pr N
    uv run infra/fly_previews.py status

    claim     print the pull request's slot, 01 to 10, taking the lowest free
              one if it has none: once the template machine is stopped, fork
              the template volume and start the slot's database machine on
              the fork. Exits 3 when all ten are taken
    deploy    deploy the commit to the slot's app with infra/fly/preview.toml
    release   destroy the slot's app's machines, its database machine and its
              volumes. The app stays. A pull request with no slot is not an error
    status    one line for each slot: free, or which pull request holds it

Which pull request holds a slot is read from Fly and kept nowhere else: the
slot's database machine, `preview-NN` in the database app, carries the
metadata `pr=N`. Fly refuses a second machine of one name in an app, so two
pull requests that pick the same free slot at once can't both have it: the
one Fly refuses removes its fork and tries the next slot.

Settings come from infra/fly/preview-slots.toml. `--dry-run` prints the fly
commands instead of running them and asks Fly nothing, so the slot it shows is
01 and the ids it can't know are placeholders.

Nothing here reads or prints a secret. Each app's deploy token is read from
the environment, `FLY_TOKEN_PREVIEWS_DB` for the database app and
`FLY_TOKEN_PREVIEW_01` to `_10` for the preview apps, and reaches fly only as
`FLY_API_TOKEN` in the environment of a fly that acts on that app. When it is
unset, fly runs on the caller's own login.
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

REPO_ROOT = Path(__file__).resolve().parent.parent
SETTINGS = Path(__file__).resolve().parent / "fly" / "preview-slots.toml"
PREVIEW_CONFIG = Path(__file__).resolve().parent / "fly" / "preview.toml"
DOCKERFILE = Path(__file__).resolve().parent / "Dockerfile"

# Exit statuses besides 0, 1 for a failure, and argparse's 2.
ALL_TAKEN = 3
COMMIT = re.compile(r"[0-9a-f]{40}")
# What Fly says when an app already has a machine of the name asked for.
NAME_TAKEN = "unique machine name violation"
PR_KEY = "pr"
GROUP_KEY = "fly_process_group"
# Fly's own token variables. Only the one for the app acted on is passed on.
TOKEN_NAMES = ("FLY_API_TOKEN", "FLY_ACCESS_TOKEN")
DB_TOKEN = "FLY_TOKEN_PREVIEWS_DB"
APP_TOKEN = "FLY_TOKEN_PREVIEW_{slot}"
READY_INTERVAL_S = 5
# How often a claim asks whether the template has stopped.
TEMPLATE_POLL_S = 5
# What pg_isready prints for a server that is up but not yet taking
# connections: starting up, shutting down, or in recovery.
REJECTING = "rejecting connections"
# A volume Fly still has attached just after its machine is destroyed is tried again.
VOLUME_TRIES = 4
VOLUME_RETRY_S = 2
# A slot's volume that nothing mounts and that is older than this belongs to
# nobody. Younger, it may be a fork whose claim hasn't started its machine yet.
OWNERLESS_AGE = timedelta(minutes=15)
# The longest one `fly ssh console` into a database may take, so a hung call
# can't overrun the claim's wait.
SSH_TIMEOUT_S = 60
LISTING_TRIES = 5
LISTING_RETRY_S = 2


class FlyError(SystemExit):
    """fly failed; what it said is in the message."""


@dataclass(frozen=True)
class Settings:
    region: str
    app_prefix: str
    slots: int
    db_app: str
    template: str
    image: str
    size: str
    memory_mb: int
    mount: str
    pgdata: str
    command: list[str]
    site_database: str
    leftover_databases: list[str]
    stop_timeout: str
    stop_signal: str
    ready_wait_s: int
    template_wait_s: int

    @classmethod
    def read(cls, path: Path = SETTINGS) -> Settings:
        data = tomllib.loads(path.read_text())
        db = data["database"]
        settings = cls(
            region=data["region"],
            app_prefix=data["app_prefix"],
            slots=int(data["slots"]),
            db_app=db["app"],
            template=db["template"],
            image=db["image"],
            size=db["size"],
            memory_mb=int(db["memory_mb"]),
            mount=db["mount"],
            pgdata=db["pgdata"],
            command=[str(part) for part in db["command"]],
            site_database=db["site_database"],
            leftover_databases=[str(name) for name in db["leftover_databases"]],
            stop_timeout=db["stop_timeout"],
            stop_signal=db["stop_signal"],
            ready_wait_s=int(db["ready_wait_s"]),
            template_wait_s=int(db["template_wait_s"]),
        )
        assert 1 <= settings.slots <= 99, "a slot is two digits"
        assert "@sha256:" in settings.image, "the database image is pinned by its digest"
        assert settings.pgdata.startswith(settings.mount + "/"), "PGDATA is inside the volume"
        # The template's name must never be one a slot could have.
        assert not settings.template.startswith("preview"), "the template's name is not a slot's"
        assert settings.site_database not in settings.leftover_databases, "the site's copy is never dropped"
        assert all(re.fullmatch(r"[a-z_]+", name) for name in settings.leftover_databases)
        assert settings.template_wait_s >= 0, "the template's wait is a number of seconds"
        return settings

    def names(self) -> list[str]:
        return [f"{slot:02d}" for slot in range(1, self.slots + 1)]

    def app(self, slot: str) -> str:
        return f"{self.app_prefix}{slot}"

    def machine_name(self, slot: str) -> str:
        return f"preview-{slot}"

    def volume_name(self, slot: str) -> str:
        # Volume names take underscores, not hyphens.
        return f"preview_{slot}"

    def known_apps(self) -> frozenset[str]:
        return frozenset([self.db_app, *(self.app(slot) for slot in self.names())])

    def token_name(self, app: str) -> str:
        if app == self.db_app:
            return DB_TOKEN
        slot = app.removeprefix(self.app_prefix)
        assert self.app(slot) == app, app
        assert slot in self.names(), app
        return APP_TOKEN.format(slot=slot)


class Fly:
    """Runs fly against the apps the settings name, each with its own token, or prints what it would run."""

    def __init__(self, settings: Settings, dry_run: bool) -> None:
        self.settings = settings
        self.dry_run = dry_run

    def _app_of(self, command: Sequence[str]) -> str:
        apps = [command[i + 1] for i, arg in enumerate(command) if arg == "--app"]
        if len(apps) != 1 or apps[0] not in self.settings.known_apps():
            # Every command names its app, and only one of the apps the settings list.
            raise SystemExit(f"Refusing a fly command for {apps or 'no app'}: {shlex.join(command)}")
        # `app` is an alias of `apps`.
        if command[1:2] in (["app"], ["apps"]):
            raise SystemExit(f"Refusing to act on an app itself: {shlex.join(command)}")
        return apps[0]

    def _env(self, app: str) -> dict[str, str]:
        env = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith("FLY_TOKEN_") and name not in TOKEN_NAMES
        }
        token = os.environ.get(self.settings.token_name(app))
        if token:
            env["FLY_API_TOKEN"] = token
        else:
            # No token for this app: fly uses the caller's own login.
            env.update({name: os.environ[name] for name in TOKEN_NAMES if name in os.environ})
        return env

    def run(
        self, *args: str, check: bool = True, timeout: float | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Run a command that changes something. In a dry run, print it and report success.

        A command that runs past `timeout` seconds is stopped and reported as status 124.
        """
        command = ["fly", *args]
        app = self._app_of(command)
        if self.dry_run:
            print(shlex.join(command))
            return subprocess.CompletedProcess(command, 0, "", "")
        try:
            result = subprocess.run(
                command, env=self._env(app), capture_output=True, text=True, check=False, timeout=timeout
            )
        except subprocess.TimeoutExpired:
            result = subprocess.CompletedProcess(command, 124, "", f"timed out after {timeout} s")
        if check and result.returncode != 0:
            raise FlyError(f"fly {' '.join(args[:2])} failed for {app}: {result.stderr.strip()}")
        return result

    def stream(self, *args: str) -> int:
        """Run a long command whose output the caller should see as it comes, such as a deploy."""
        command = ["fly", *args]
        app = self._app_of(command)
        if self.dry_run:
            print(shlex.join(command))
            return 0
        return subprocess.run(command, env=self._env(app), check=False).returncode

    def listed(self, kind: str, app: str) -> list[dict[str, Any]]:
        """`fly machine list` or `fly volumes list` as JSON. A dry run lists nothing."""
        if self.dry_run:
            return []
        result = self.run(kind, "list", "--app", app, "--json")
        found = json.loads(result.stdout or "[]")
        assert isinstance(found, list), f"fly {kind} list gave {type(found).__name__}, not a list"
        return found


def _field(entry: dict[str, Any], name: str) -> Any:
    return next((value for key, value in entry.items() if key.lower() == name), None)


def metadata(machine: dict[str, Any]) -> dict[str, str]:
    config = _field(machine, "config") or {}
    return {str(k): str(v) for k, v in (_field(config, "metadata") or {}).items()}


def pull_request(value: str) -> str:
    if not re.fullmatch(r"[1-9][0-9]{0,8}", value):
        raise argparse.ArgumentTypeError(f"{value!r} isn't a pull request's number")
    return value


def slot_machines(settings: Settings, machines: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Each taken slot's database machine, by slot. The template is never one."""
    by_name = {settings.machine_name(slot): slot for slot in settings.names()}
    taken: dict[str, dict[str, Any]] = {}
    for machine in machines:
        slot = by_name.get(str(_field(machine, "name")))
        if slot is not None:
            taken[slot] = machine
    return taken


def held_by(settings: Settings, machines: list[dict[str, Any]], pr: str) -> list[tuple[str, dict[str, Any]]]:
    """Each slot whose database machine carries `pr=<pr>`, lowest first, with its machine."""
    for machine in machines:
        if metadata(machine).get(PR_KEY) == pr and _field(machine, "name") == settings.template:
            raise SystemExit(f"The template machine carries {PR_KEY}={pr}. Fix its metadata by hand.")
    return sorted(
        (slot, machine)
        for slot, machine in slot_machines(settings, machines).items()
        if metadata(machine).get(PR_KEY) == pr
    )


def created(volume: dict[str, Any]) -> datetime | None:
    """When fly says the volume was made, from `created_at`, or None when it doesn't say."""
    value = _field(volume, "created_at")
    try:
        made = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return made if made.tzinfo else made.replace(tzinfo=UTC)


def ownerless(settings: Settings, volumes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The slots' volumes that belong to nobody: no machine has them attached
    (`attached_machine_id`), and they are older than OWNERLESS_AGE (`created_at`).

    A claim that dies between its fork and its machine, or a release that dies
    between its database machine and its volumes, leaves one. The age keeps a
    fork whose claim hasn't yet started its machine. A volume whose age or
    attachment fly doesn't give is kept.
    """
    names = {settings.volume_name(slot) for slot in settings.names()}
    now = datetime.now(UTC)
    found = []
    for volume in volumes:
        made = created(volume)
        if (
            _field(volume, "name") in names
            # Fails closed: a listing without the field marks nothing.
            and any(key.lower() == "attached_machine_id" for key in volume)
            and not _field(volume, "attached_machine_id")
            and "destroy" not in str(_field(volume, "state"))
            and made is not None
            and now - made > OWNERLESS_AGE
        ):
            found.append(volume)
    assert all(_field(v, "name") != settings.template for v in found)
    return found


def sweep(fly: Fly) -> None:
    """Destroy the volumes that belong to nobody. `claim` and `release` do this first."""
    for volume in ownerless(fly.settings, fly.listed("volumes", fly.settings.db_app)):
        print(
            f"Removing {_field(volume, 'name')} {_field(volume, 'id')}, which belongs to nobody.",
            file=sys.stderr,
        )
        try:
            destroy_volume(fly, str(_field(volume, "id")))
        except SystemExit as refused:
            # One leftover mustn't stop every pull request's claim and release.
            print(f"Warning: {refused.code}", file=sys.stderr)


def run_command(settings: Settings, slot: str, volume_id: str, pr: str) -> list[str]:
    """The `fly machine run` for a slot's database, on its fork."""
    group = settings.machine_name(slot)
    flags = ["--app", settings.db_app, "--region", settings.region, "--name", group]
    flags += ["--vm-size", settings.size, "--vm-memory", str(settings.memory_mb)]
    flags += [
        "--volume",
        f"{volume_id}:{settings.mount}",
        "--env",
        f"PGDATA={settings.pgdata}",
    ]
    # The group names the machine's address, preview-NN.process.<db app>.internal,
    # which the slot's app's DATABASE_URL already holds.
    flags += ["--metadata", f"{GROUP_KEY}={group}", "--metadata", f"{PR_KEY}={pr}"]
    flags += ["--restart", "always", "--detach"]
    stop = {"stop_config": {"timeout": settings.stop_timeout, "signal": settings.stop_signal}}
    flags += ["--machine-config", json.dumps(stop)]
    # `--` ends fly's own flags, so postgres's `-c` reach postgres.
    return ["machine", "run", settings.image, *flags, "--", *settings.command]


def in_database(
    fly: Fly, machine_id: str, command: Sequence[str], timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    """Run a command inside a database machine. Its local connections need no password.

    It is stopped after `timeout` seconds, SSH_TIMEOUT_S at most.
    """
    limit = SSH_TIMEOUT_S if timeout is None else min(SSH_TIMEOUT_S, timeout)
    return fly.run(
        "ssh",
        "console",
        "--app",
        fly.settings.db_app,
        "--machine",
        machine_id,
        "--command",
        shlex.join(command),
        check=False,
        timeout=limit,
    )


def wait_until_ready(fly: Fly, machine_id: str, wait_s: int, pr: str) -> None:
    deadline = time.monotonic() + wait_s
    while True:
        # A call that times out counts as not ready yet, and never runs past the deadline by much.
        left = max(1.0, deadline - time.monotonic())
        answer = in_database(fly, machine_id, ["pg_isready", "-U", "postgres"], timeout=left)
        if answer.returncode == 0 and (fly.dry_run or "accepting connections" in answer.stdout):
            return
        if time.monotonic() >= deadline:
            said = (answer.stdout + answer.stderr).strip() or "nothing"
            if REJECTING in answer.stdout:
                raise SystemExit(
                    f"The database machine {machine_id} didn't pass pg_isready within {wait_s} s: "
                    f"it said {said}, which Postgres says while it starts up, shuts down or replays "
                    f"its log. `fly logs --app {fly.settings.db_app} --machine {machine_id} --no-tail` "
                    "shows which. A replay can take hours when the template wasn't shut down cleanly "
                    f"before the fork. `release --pr {pr}` and a new run give a new fork."
                )
            raise SystemExit(
                f"The database machine {machine_id} didn't pass pg_isready within {wait_s} s. It said: {said}"
            )
        time.sleep(min(READY_INTERVAL_S, max(0.0, deadline - time.monotonic())))


def prepare(fly: Fly, machine_id: str, wait_s: int, pr: str) -> None:
    """Wait for a new database, and drop what a nightly copy left.

    A copy that failed can leave its databases on a stopped template.
    """
    wait_until_ready(fly, machine_id, wait_s, pr)
    for name in fly.settings.leftover_databases:
        sql = f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"
        dropped = in_database(fly, machine_id, ["psql", "-U", "postgres", "-d", "postgres", "-c", sql])
        if dropped.returncode != 0:
            raise FlyError(f"Dropping {name} failed: {dropped.stderr.strip() or 'fly said nothing'}")


def template_volume(fly: Fly) -> str:
    if fly.dry_run:
        return "<template volume id>"
    settings = fly.settings
    found = [v for v in fly.listed("volumes", settings.db_app) if _field(v, "name") == settings.template]
    if len(found) != 1:
        raise SystemExit(f"{settings.db_app} has {len(found)} volumes named {settings.template}, not one.")
    return str(_field(found[0], "id"))


def template_state(fly: Fly) -> str:
    """The template machine's state, as `fly machine list` gives it."""
    settings = fly.settings
    found = [m for m in fly.listed("machine", settings.db_app) if _field(m, "name") == settings.template]
    if len(found) != 1:
        raise SystemExit(f"{settings.db_app} has {len(found)} machines named {settings.template}, not one.")
    return str(_field(found[0], "state"))


def wait_for_stopped_template(fly: Fly, deadline: float, announced: bool) -> bool:
    """Return once the template machine is stopped, or stop the claim at `deadline`.

    A fork of a running template's volume holds the log written since its last
    checkpoint, and its Postgres replays all of it before it takes a connection:
    on 2026-12-06 a fork taken mid-copy had 1.8 GB to replay at 0.1 MB a second.
    A fork of a template that was stopped cleanly starts at once. A template
    Fly killed at its stop timeout, or one that crashed, also reads `stopped`
    and leaves log to replay; this can't see that, and the claim then fails if
    the replay outlasts `ready_wait_s`, saying what pg_isready said. The template could be woken in
    the second or two between this reading and the fork; such a fork has only
    seconds of log to replay, so that race is left.

    Says once on standard error that it is waiting, and returns whether it has.
    """
    if fly.dry_run:
        return announced
    settings = fly.settings
    while (state := template_state(fly)) != "stopped":
        if time.monotonic() >= deadline:
            raise SystemExit(
                f"The template machine {settings.template} in {settings.db_app} is still {state} after "
                f"{settings.template_wait_s} s, so nothing was made. A nightly copy stops the template "
                "when it ends, about twenty minutes after it starts: if one may be at work, run this job "
                "again then. If the template still runs after that, a copy was cut off before it could "
                'stop it. Run the "Template check" workflow, or `uv run infra/fly_snapshot.py age`: it '
                "stops a template no copy is using and leaves alone one that a copy is using. Then run "
                'this job again. infra/README.md, "The nightly copy", says more.'
            )
        if not announced:
            print(
                f"The template machine {settings.template} is {state}: waiting for the nightly copy "
                f"to finish, for up to {settings.template_wait_s} s.",
                file=sys.stderr,
            )
            announced = True
        time.sleep(min(TEMPLATE_POLL_S, max(0.0, deadline - time.monotonic())))
    return announced


def destroy_volume(fly: Fly, volume_id: str) -> None:
    """Destroy a volume, trying again while Fly still has it attached to a machine just destroyed."""
    stderr = ""
    for attempt in range(1, VOLUME_TRIES + 1):
        result = fly.run("volumes", "destroy", volume_id, "--app", fly.settings.db_app, "--yes", check=False)
        if result.returncode == 0:
            return
        stderr = result.stderr.strip()
        if attempt < VOLUME_TRIES:
            time.sleep(VOLUME_RETRY_S)
    raise FlyError(
        f"the volume {volume_id} is left in {fly.settings.db_app}: fly would not destroy it "
        f"({stderr}). Once nothing mounts it and it is 15 minutes old, the next claim "
        "or release removes it, or destroy it by hand."
    )


def take(fly: Fly, slot: str, template_id: str, pr: str) -> str | None:
    """Fork the template and start the slot's database on it.

    Returns the machine's id, or None when another pull request took the slot first.
    """
    settings = fly.settings
    forked = fly.run(
        "volumes",
        "fork",
        template_id,
        "--app",
        settings.db_app,
        "--name",
        settings.volume_name(slot),
        "--json",
    )
    fork_id = "<fork volume id>" if fly.dry_run else str(_field(json.loads(forked.stdout), "id"))
    assert fork_id != template_id, "a fork is a new volume"
    started = fly.run(*run_command(settings, slot, fork_id, pr), check=False)
    if started.returncode == 0:
        return "<machine id>" if fly.dry_run else machine_id_of(fly, slot, pr)
    taken = NAME_TAKEN in started.stderr
    try:
        # Fly may have made the machine before it failed. It goes first, or the
        # fork stays attached. A machine of the name another pull request
        # holds carries that one's number, and is left alone.
        if not taken:
            for held_slot, machine in held_by(settings, fly.listed("machine", settings.db_app), pr):
                if held_slot == slot:
                    destroy_machine(fly, settings.db_app, str(_field(machine, "id")))
        destroy_volume(fly, fork_id)
    except SystemExit as cleanup:
        # The first error is the one that matters; this one is said beside it.
        print(f"Cleaning up slot {slot} failed too: {cleanup.code}", file=sys.stderr)
    if taken:
        print(f"Slot {slot} was taken meanwhile; trying the next.", file=sys.stderr)
        return None
    raise FlyError(f"Starting the database for slot {slot} failed: {started.stderr.strip()}")


def machine_id_of(fly: Fly, slot: str, pr: str) -> str:
    """The new database machine's id. Fly's listing can lag behind a machine just made."""
    for attempt in range(1, LISTING_TRIES + 1):
        for held_slot, machine in held_by(fly.settings, fly.listed("machine", fly.settings.db_app), pr):
            if held_slot == slot:
                return str(_field(machine, "id"))
        if attempt < LISTING_TRIES:
            time.sleep(LISTING_RETRY_S)
    raise SystemExit(
        f"Started slot {slot}'s database, but fly doesn't list it for pull request {pr}. "
        "The next claim prepares it."
    )


def destroy_machine(fly: Fly, app: str, machine_id: str) -> None:
    fly.run("machine", "destroy", machine_id, "--app", app, "--force")


def keep_one(fly: Fly, pr: str, machines: list[dict[str, Any]]) -> tuple[str, dict[str, Any]] | None:
    """The pull request's slot. If it holds more than one, the lowest is kept and the rest freed."""
    held = held_by(fly.settings, machines, pr)
    for slot, database in held[1:]:
        print(
            f"Pull request {pr} holds slot {slot} as well as {held[0][0]}; freeing {slot}.", file=sys.stderr
        )
        free(fly, slot, database)
    return held[0] if held else None


def claim(fly: Fly, pr: str, wait_s: int) -> str:
    settings = fly.settings
    sweep(fly)
    machines = fly.listed("machine", settings.db_app)
    held = keep_one(fly, pr, machines)
    if held is not None:
        # An earlier run may have died before its database was ready. Doing it again is harmless.
        slot, database = held
        prepare(fly, str(_field(database, "id")), wait_s, pr)
        return slot
    taken = slot_machines(settings, machines)
    free_slots = [slot for slot in settings.names() if slot not in taken]
    if not free_slots:
        raise SystemExit(ALL_TAKEN)
    template_id = template_volume(fly)
    deadline = time.monotonic() + settings.template_wait_s
    announced = False
    for slot in free_slots:
        # Read again for each slot: losing one to another pull request lets time pass.
        announced = wait_for_stopped_template(fly, deadline, announced)
        machine_id = take(fly, slot, template_id, pr)
        if machine_id is not None:
            prepare(fly, machine_id, wait_s, pr)
            return slot
        if fly.dry_run:
            break
    raise SystemExit(ALL_TAKEN)


def slot_of(fly: Fly, pr: str) -> str | None:
    if fly.dry_run:
        print(
            "Dry run: Fly is not asked, so slot 01 stands for the pull request's slot.",
            file=sys.stderr,
        )
        return "01"
    held = keep_one(fly, pr, fly.listed("machine", fly.settings.db_app))
    return held[0] if held else None


def deploy_command(settings: Settings, slot: str, pr: str, commit: str) -> list[str]:
    """Build the commit on Fly's builder and deploy it as one machine of the slot's app."""
    app = settings.app(slot)
    env = {
        "FIELDCLUB_PUBLIC_URL": f"https://{app}.fly.dev",
        # The pull request's, not the slot's: a closed pull request's objects
        # stay until the bucket's expiry rule removes them, and the next pull
        # request in the slot mustn't be shown them.
        "FIELDCLUB_S3_PREFIX": f"pr-{pr}",
        "FIELDCLUB_PREVIEW": pr,
    }
    return [
        "deploy",
        str(REPO_ROOT),
        "--app",
        app,
        "--config",
        str(PREVIEW_CONFIG),
        # Given here rather than in preview.toml, so it doesn't depend on
        # where fly resolves a path in the file from.
        "--dockerfile",
        str(DOCKERFILE),
        "--remote-only",
        "--ha=false",
        # The apps' addresses are allocated once, at set-up.
        "--no-public-ips",
        "--image-label",
        commit,
        "--wait-timeout",
        "10m",
        *[flag for name, value in env.items() for flag in ("--env", f"{name}={value}")],
    ]


def deploy(fly: Fly, pr: str, commit: str) -> int:
    slot = slot_of(fly, pr)
    if slot is None:
        raise SystemExit(f"Pull request {pr} has no preview. Run `claim --pr {pr}` first.")
    print(f"Deploying {commit} to {fly.settings.app(slot)}.", file=sys.stderr)
    return fly.stream(*deploy_command(fly.settings, slot, pr, commit))


def free(fly: Fly, slot: str, database: dict[str, Any]) -> None:
    """Destroy a slot's app's machines, its database machine, then its volumes."""
    settings = fly.settings
    name = str(_field(database, "name"))
    assert name == settings.machine_name(slot), name
    assert name != settings.template, name
    # The volumes are listed before the database machine goes. Until it goes no
    # claim can take the slot, so a fork another run makes for it afterwards
    # isn't in this list and is left alone.
    volumes = [
        volume
        for volume in fly.listed("volumes", settings.db_app)
        if _field(volume, "name") == settings.volume_name(slot)
    ]
    if fly.dry_run:
        app_machines: list[dict[str, Any]] = [{"id": "<app machine id>"}]
        volumes = [{"id": "<volume id>", "name": settings.volume_name(slot)}]
    else:
        app_machines = fly.listed("machine", settings.app(slot))
    for machine in app_machines:
        destroy_machine(fly, settings.app(slot), str(_field(machine, "id")))
    destroy_machine(fly, settings.db_app, str(_field(database, "id")))
    # The database machine is gone, so the slot is free whatever happens to its volumes.
    for volume in volumes:
        assert _field(volume, "name") != settings.template
        try:
            destroy_volume(fly, str(_field(volume, "id")))
        except SystemExit as refused:
            print(f"Warning: slot {slot} is free, but {refused.code}", file=sys.stderr)


def release(fly: Fly, pr: str) -> None:
    settings = fly.settings
    sweep(fly)
    if fly.dry_run:
        held = [("01", {"id": "<database machine id>", "name": settings.machine_name("01")})]
    else:
        held = held_by(settings, fly.listed("machine", settings.db_app), pr)
    if not held:
        print(f"Pull request {pr} has no preview: nothing to release.")
        return
    for slot, database in held:
        free(fly, slot, database)
        print(f"Released slot {slot} from pull request {pr}.")


def status(fly: Fly) -> None:
    settings = fly.settings
    taken = slot_machines(settings, fly.listed("machine", settings.db_app))
    for slot in settings.names():
        machine = taken.get(slot)
        if machine is None:
            print(f"{slot} free")
            continue
        pr = metadata(machine).get(PR_KEY)
        holder = f"pull request {pr}" if pr else "taken, with no pull request recorded"
        print(f"{slot} {holder}, since {_field(machine, 'created_at') or 'a time fly did not report'}")
    for volume in ownerless(settings, fly.listed("volumes", settings.db_app)):
        print(
            f"{_field(volume, 'name')} {_field(volume, 'id')} belongs to nobody, made "
            f"{_field(volume, 'created_at')}. The next claim or release removes it."
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fly_previews.py", description="Run OpenAntiquity's previews on Fly.io."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the fly commands instead of running them",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    claim_parser = commands.add_parser(
        "claim", help="print the pull request's slot, taking one if it has none"
    )
    claim_parser.add_argument("--pr", type=pull_request, required=True)
    claim_parser.add_argument(
        "--wait",
        type=int,
        help="seconds to wait for a new database (default: the settings' ready_wait_s)",
    )
    deploy_parser = commands.add_parser("deploy", help="deploy a commit to the pull request's slot")
    deploy_parser.add_argument("--pr", type=pull_request, required=True)
    deploy_parser.add_argument("--commit", required=True, help="the whole commit id to deploy")
    commands.add_parser("release", help="give the pull request's slot up").add_argument(
        "--pr", type=pull_request, required=True
    )
    commands.add_parser("status", help="what holds each slot")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    fly = Fly(Settings.read(), dry_run=args.dry_run)
    if args.command == "claim":
        wait_s = fly.settings.ready_wait_s if args.wait is None else args.wait
        try:
            slot = claim(fly, args.pr, max(0, wait_s))
        except SystemExit as stop:
            if stop.code != ALL_TAKEN:
                raise
            print(
                f"All {fly.settings.slots} previews are taken, so pull request {args.pr} has none.",
                file=sys.stderr,
            )
            return ALL_TAKEN
        print(slot)
    elif args.command == "deploy":
        if not COMMIT.fullmatch(args.commit):
            raise SystemExit(f"{args.commit!r} isn't a whole commit id. Give all 40 characters.")
        return deploy(fly, args.pr, args.commit)
    elif args.command == "release":
        release(fly, args.pr)
    else:
        if fly.dry_run:
            raise SystemExit("status only reads, so it has no dry run.")
        status(fly)
    return 0


if __name__ == "__main__":
    sys.exit(main())
