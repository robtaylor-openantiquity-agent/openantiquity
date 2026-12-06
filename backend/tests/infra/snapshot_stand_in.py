# ruff: noqa: T201 - a stand-in for command-line tools: what it prints is its answer
"""A stand-in for `psql`, `pg_dump`, `pg_restore` and `pg_isready`, for test_snapshot_script.py.

It is copied into a folder at the front of the script's PATH under each tool's
name, and acts by the name it was called with. Each call is written to
`$FAKE_STATE/calls.jsonl`: the tool, its arguments, the password it was given,
and, for psql, the script or session it was sent. What it answers is set by
`FAKE_*` variables.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

TOOL = Path(sys.argv[0]).name
ARGS = sys.argv[1:]
STATE = Path(os.environ["FAKE_STATE"])
SNAPSHOT_ID = "00000003-0000001B-1"
# The backend of the lock's session, as the server gives it.
LOCK_PID = 4242


def log(**extra: object) -> None:
    entry = {"tool": TOOL, "args": ARGS, "pgpassword": os.environ.get("PGPASSWORD"), **extra}
    with (STATE / "calls.jsonl").open("a") as out:
        out.write(json.dumps(entry) + "\n")


def value(flag: str) -> str | None:
    return ARGS[ARGS.index(flag) + 1] if flag in ARGS else None


def variables() -> dict[str, str]:
    """psql's `-v name=value` settings."""
    found = {}
    for i, arg in enumerate(ARGS):
        if arg == "-v":
            name, _, setting = ARGS[i + 1].partition("=")
            found[name] = setting
    return found


def counts(live: bool) -> str:
    return os.environ["FAKE_LIVE" if live else "FAKE_RESTORED"]


def run_script(path: Path, live: bool) -> int:
    """Act out a psql script: `\\o`, `\\gexec`, `\\setenv`, `\\i` and `\\!`."""
    env = dict(os.environ)
    names = variables()
    out: Path | None = None
    for raw in path.read_text().splitlines():
        line = raw.strip()
        for name, setting in names.items():
            line = line.replace(f":{name}", setting)
        if line.startswith("\\o"):
            target = line[2:].strip()
            out = Path(target) if target else None
        elif line.startswith("\\i "):
            status = run_script(Path(line[3:].strip()), live)
            if status:
                return status
        elif line.endswith("\\gexec"):
            if os.environ.get("FAKE_COUNT_FAIL") == ("live" if live else "copy"):
                print("ERROR:  permission denied for table findings", file=sys.stderr)
                return 3
            assert out is not None, "counts are written to a file"
            out.write_text(counts(live))
        elif line.startswith("\\setenv "):
            name, _, setting = line[8:].partition(" ")
            env[name] = setting.replace(":snapshot", SNAPSHOT_ID)
        elif line.startswith("\\!"):
            subprocess.run(["sh", "-c", line[2:]], env=env, check=False)
    return 0


def psql() -> int:
    sql = value("-c") or ""
    script = value("-f")
    target = value("-d") or ""
    if script:
        log(script=Path(script).read_text())
        return run_script(Path(script), "://" in target)
    if not sql:
        return session()
    log()
    if "pg_ctl stop" in sql:
        if os.environ.get("FAKE_NEVER_READY"):
            print(f'psql: error: could not translate host name "{value("-h")}"', file=sys.stderr)
            return 2
        if os.environ.get("FAKE_LOCK_HELD"):
            # Another copy holds the lock, so the stop leaves the template running.
            print("NOTICE:  another copy holds the lock", file=sys.stderr)
            return 0
        (STATE / "stopped").write_text(sql)
        if os.environ.get("FAKE_STOP") == "odd":
            print("ERROR:  permission denied to COPY to or from an external program", file=sys.stderr)
            return 1
        print('ERROR:  program "pg_ctl stop -m fast --no-wait" failed', file=sys.stderr)
        print("FATAL:  terminating connection due to administrator command", file=sys.stderr)
        print("server closed the connection unexpectedly", file=sys.stderr)
        return 2
    if os.environ.get("FAKE_LOCK_LOST") and "lost its lock" in sql:
        print("ERROR:  the copy lost its lock on the template", file=sys.stderr)
        return 1
    fail = os.environ.get("FAKE_FAIL_SQL")
    if fail and fail in sql:
        print(f"psql: error: {target} refused", file=sys.stderr)
        return 1
    output = value("-o")
    if output:
        exists = "1\n" if os.environ.get("FAKE_SITE_EXISTS", "1") == "1" else ""
        Path(output).write_text(exists if "pg_database" in sql else "")
    return 0


def session() -> int:
    """The lock's session, read from standard input until it ends."""
    out: Path | None = None
    asked = False
    said = []
    for raw in sys.stdin:
        line = raw.strip()
        said.append(line)
        if line.startswith("\\o") and line[2:].strip():
            out = Path(line[2:].strip())
        elif "pg_try_advisory_lock" in line:
            asked = True
        elif line == "\\o" and asked and out is not None:
            if os.environ.get("FAKE_LOCK_SILENT"):
                # The session ended before it answered.
                break
            out.write_text(f"{'false' if os.environ.get('FAKE_LOCK_HELD') else 'true'}|{LOCK_PID}\n")
        elif line == "\\q":
            break
    log(session=said)
    return 0


def pg_dump() -> int:
    log()
    if os.environ.get("FAKE_DUMP_FAIL"):
        print(f"pg_dump: error: connection to server at {value('-d')} failed", file=sys.stderr)
        print(f"pg_dump: password {os.environ.get('PGPASSWORD')} was refused", file=sys.stderr)
        return 1
    folder = Path(value("-f") or "")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "toc.dat").write_text("toc")
    return 0


def pg_restore() -> int:
    log()
    if os.environ.get("FAKE_RESTORE_HANG"):
        import time

        (STATE / "restoring").write_text("")
        time.sleep(60)
    if os.environ.get("FAKE_RESTORE_FAIL"):
        print("pg_restore: error: could not execute query", file=sys.stderr)
        return 1
    return 0


def pg_isready() -> int:
    log()
    if value("-h") == os.environ.get("TEMPLATE_WAKE"):
        # The proxy starts the machine; the first knock isn't answered.
        return 2
    return 2 if os.environ.get("FAKE_NEVER_READY") else 0


if __name__ == "__main__":
    sys.exit({"psql": psql, "pg_dump": pg_dump, "pg_restore": pg_restore, "pg_isready": pg_isready}[TOOL]())
