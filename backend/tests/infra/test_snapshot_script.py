"""`infra/fly/snapshot.sh` copies the live database into the previews' template.

The real script is run with bash, with stand-ins for `pg_dump`, `pg_restore`
and `psql` first on its `PATH`. Each stand-in records what it was called with,
and whether it was given the template's password, and answers as the test
asks. Nothing here reaches a database.
"""

from __future__ import annotations

import json
import os
import re
import signal
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "infra" / "fly" / "snapshot.sh"

LIVE_PASSWORD = "s3cret-live-pass"
POOLED = f"postgresql://reader:{LIVE_PASSWORD}@pgbouncer.abc123.flympg.net/fieldclub?sslmode=require"
DIRECT = f"postgresql://reader:{LIVE_PASSWORD}@direct.abc123.flympg.net/fieldclub?sslmode=require"
TEMPLATE_PASSWORD = "t3mplate-pass"
TEMPLATE_HOST = "template.process.openantiquity-previews-db.internal"

# The live tables' counts before the dump and after it, and what the copy holds.
BEFORE = "findings|30\nrecords|1000\nsessions|5\n"
AFTER = "findings|31\nrecords|1000\nsessions|4\n"
RESTORED = "findings|30\nrecords|1000\nsessions|5\n"

STAND_IN = """#!/usr/bin/env python3
import json, os, sys
tool = os.path.basename(sys.argv[0])
args = sys.argv[1:]
state = os.environ["FAKE_STATE"]
with open(os.path.join(state, "calls.jsonl"), "a") as out:
    out.write(json.dumps({"tool": tool, "args": args, "pgpassword": os.environ.get("PGPASSWORD")}) + "\\n")

def value(flag):
    return args[args.index(flag) + 1] if flag in args else None

sql = value("-c") or ""
target = value("-d") or ""
if tool == "pg_dump":
    if os.environ.get("FAKE_DUMP_FAIL"):
        print("pg_dump: error: connection to server at " + target + " failed", file=sys.stderr)
        print("pg_dump: error: the dump was cut short", file=sys.stderr)
        sys.exit(1)
    os.makedirs(value("-f"), exist_ok=True)
    with open(os.path.join(value("-f"), "toc.dat"), "w") as dumped:
        dumped.write("toc")
    sys.exit(0)
if tool == "pg_restore":
    if os.environ.get("FAKE_RESTORE_HANG"):
        open(os.path.join(state, "restoring"), "w").close()
        import time
        time.sleep(60)
    if os.environ.get("FAKE_RESTORE_FAIL"):
        print("pg_restore: error: could not execute query", file=sys.stderr)
        sys.exit(1)
    sys.exit(0)
fail = os.environ.get("FAKE_FAIL_SQL")
if fail and fail in sql:
    print("psql: error: " + target + " refused", file=sys.stderr)
    sys.exit(1)
output = value("-o")
if output:
    if "query_to_xml" in sql:
        if "://" in target:
            counter = os.path.join(state, "live-counts")
            n = int(open(counter).read()) if os.path.exists(counter) else 0
            open(counter, "w").write(str(n + 1))
            text = os.environ["FAKE_BEFORE"] if n == 0 else os.environ["FAKE_AFTER"]
        else:
            text = os.environ["FAKE_RESTORED"]
    elif "pg_database" in sql:
        text = "1\\n" if os.environ.get("FAKE_SITE_EXISTS", "1") == "1" else ""
    else:
        text = ""
    with open(output, "w") as out:
        out.write(text)
"""


@pytest.fixture
def tools(tmp_path: Path) -> dict[str, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("pg_dump", "pg_restore", "psql"):
        stand_in = bin_dir / name
        stand_in.write_text(STAND_IN)
        stand_in.chmod(stand_in.stat().st_mode | stat.S_IXUSR)
    state = tmp_path / "state"
    state.mkdir()
    return {"bin": bin_dir, "state": state, "work": tmp_path / "work"}


def run(tools: dict[str, Path], **env: str) -> subprocess.CompletedProcess[str]:
    environ = {
        "PATH": f"{tools['bin']}{os.pathsep}{os.environ['PATH']}",
        "HOME": os.environ.get("HOME", "/tmp"),
        "FAKE_STATE": str(tools["state"]),
        "FAKE_BEFORE": BEFORE,
        "FAKE_AFTER": AFTER,
        "FAKE_RESTORED": RESTORED,
        "DATABASE_URL": POOLED,
        "TEMPLATE_PGPASSWORD": TEMPLATE_PASSWORD,
        "TEMPLATE_HOST": TEMPLATE_HOST,
        "SNAPSHOT_WORK": str(tools["work"]),
        **env,
    }
    return subprocess.run(
        ["bash", str(SCRIPT)], env=environ, capture_output=True, text=True, timeout=60, check=False
    )


def calls(tools: dict[str, Path]) -> list[dict[str, Any]]:
    log = tools["state"] / "calls.jsonl"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


def on_template(tools: dict[str, Path]) -> list[dict[str, Any]]:
    """Every call that reached the template's server."""
    return [call for call in calls(tools) if TEMPLATE_HOST in call["args"]]


def statements(tools: dict[str, Path]) -> list[str]:
    """The SQL each `psql` on the template was given, in order."""
    return [call["args"][call["args"].index("-c") + 1] for call in on_template(tools) if "-c" in call["args"]]


def printed(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


def assert_incoming_dropped_and_site_left(tools: dict[str, Path]) -> None:
    sql = statements(tools)
    assert "CREATE DATABASE incoming" in sql
    assert sql[-1] == "DROP DATABASE IF EXISTS incoming WITH (FORCE)"
    assert not [statement for statement in sql if "RENAME" in statement]
    assert not [statement for statement in sql if statement.startswith("DROP DATABASE site")]
    assert "CHECKPOINT" not in sql


def test_a_good_run_swaps_the_copy_in_and_checkpoints(tools: dict[str, Path]) -> None:
    result = run(tools)

    assert result.returncode == 0, printed(result)
    sql = statements(tools)
    assert sql[:3] == [
        "DROP DATABASE IF EXISTS incoming WITH (FORCE)",
        "DROP DATABASE IF EXISTS site_old WITH (FORCE)",
        "CREATE DATABASE incoming",
    ]
    vacuum = sql.index("VACUUM (ANALYZE)")
    comment = next(
        i for i, statement in enumerate(sql) if statement.startswith("COMMENT ON DATABASE incoming")
    )
    swap = next(i for i, statement in enumerate(sql) if "RENAME" in statement)
    assert vacuum < comment < swap
    # One statement string is one transaction: both names change or neither does.
    assert re.search(
        r"ALTER DATABASE site RENAME TO site_old; ALTER DATABASE incoming RENAME TO site", sql[swap]
    )
    assert sql[swap + 1 :] == ["DROP DATABASE site_old WITH (FORCE)", "CHECKPOINT"]
    restored = [call for call in calls(tools) if call["tool"] == "pg_restore"]
    assert len(restored) == 1
    assert restored[0]["args"][-1] == str(tools["work"] / "dump")
    assert "incoming" in restored[0]["args"]


def test_the_stamp_is_the_dump_s_time_in_utc(tools: dict[str, Path]) -> None:
    result = run(tools)

    assert result.returncode == 0, printed(result)
    comment = next(statement for statement in statements(tools) if statement.startswith("COMMENT"))
    assert re.fullmatch(r"COMMENT ON DATABASE incoming IS 'dumped \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ'", comment)


def test_the_first_run_has_no_site_to_set_aside(tools: dict[str, Path]) -> None:
    result = run(tools, FAKE_SITE_EXISTS="0")

    assert result.returncode == 0, printed(result)
    sql = statements(tools)
    swap = next(statement for statement in sql if "RENAME" in statement)
    assert "site_old" not in swap
    assert "ALTER DATABASE incoming RENAME TO site" in swap
    assert sql[-1] == "CHECKPOINT"


def test_the_dump_reads_the_direct_address_and_the_template_gets_only_its_own_password(
    tools: dict[str, Path],
) -> None:
    run(tools)

    dumped = [call for call in calls(tools) if call["tool"] == "pg_dump"]
    assert len(dumped) == 1
    args = dumped[0]["args"]
    assert args[args.index("-d") + 1] == DIRECT
    assert {"--no-owner", "--no-privileges", "-Fd"} <= set(args)
    assert "--exclude-extension=pg_stat_monitor" in args
    assert "--exclude-extension=pgaudit" in args
    for call in calls(tools):
        if TEMPLATE_HOST in call["args"]:
            assert call["pgpassword"] == TEMPLATE_PASSWORD
        else:
            assert call["pgpassword"] is None
            assert TEMPLATE_PASSWORD not in json.dumps(call)


def test_the_live_tables_are_counted_before_and_after_the_dump(tools: dict[str, Path]) -> None:
    run(tools)

    order = [
        "count"
        if "query_to_xml" in json.dumps(call["args"]) and "://" in json.dumps(call["args"])
        else call["tool"]
        for call in calls(tools)
        if call["tool"] == "pg_dump" or "://" in json.dumps(call["args"])
    ]
    assert order == ["count", "pg_dump", "count"]


def test_a_failed_dump_touches_nothing_on_the_template(tools: dict[str, Path]) -> None:
    result = run(tools, FAKE_DUMP_FAIL="1")

    assert result.returncode != 0
    assert on_template(tools) == []
    assert "dump" in result.stdout.splitlines()[-1]


def test_a_failed_restore_drops_incoming_and_leaves_site(tools: dict[str, Path]) -> None:
    result = run(tools, FAKE_RESTORE_FAIL="1")

    assert result.returncode != 0
    assert_incoming_dropped_and_site_left(tools)
    assert "restore" in result.stdout.splitlines()[-1]


def test_a_missing_table_drops_incoming_and_leaves_site(tools: dict[str, Path]) -> None:
    result = run(tools, FAKE_RESTORED="findings|30\nrecords|1000\n")

    assert result.returncode != 0
    assert_incoming_dropped_and_site_left(tools)
    assert "sessions" in result.stdout.splitlines()[-1]


@pytest.mark.parametrize("findings", ["29", "32"])
def test_a_count_out_of_range_drops_incoming_and_leaves_site(tools: dict[str, Path], findings: str) -> None:
    # The live count went from 30 to 31 while the dump ran, so the copy holds 30 or 31.
    result = run(tools, FAKE_RESTORED=f"findings|{findings}\nrecords|1000\nsessions|5\n")

    assert result.returncode != 0
    assert_incoming_dropped_and_site_left(tools)
    assert "findings" in result.stdout.splitlines()[-1]


def test_a_failed_swap_drops_incoming(tools: dict[str, Path]) -> None:
    result = run(tools, FAKE_FAIL_SQL="RENAME")

    assert result.returncode != 0
    assert statements(tools)[-1] == "DROP DATABASE IF EXISTS incoming WITH (FORCE)"
    assert "CHECKPOINT" not in statements(tools)


@pytest.mark.parametrize(
    "address",
    [
        DIRECT,
        f"postgresql://reader:{LIVE_PASSWORD}@openantiquity.flympg.net/fieldclub",
        f"mysql://reader:{LIVE_PASSWORD}@pgbouncer.abc123.flympg.net/fieldclub",
        "",
    ],
)
def test_an_address_that_isn_t_the_pooled_one_is_refused(tools: dict[str, Path], address: str) -> None:
    result = run(tools, DATABASE_URL=address)

    assert result.returncode != 0
    assert calls(tools) == []
    assert LIVE_PASSWORD not in printed(result)


@pytest.mark.parametrize("missing", ["TEMPLATE_PGPASSWORD", "TEMPLATE_HOST"])
def test_a_missing_setting_is_refused(tools: dict[str, Path], missing: str) -> None:
    result = run(tools, **{missing: ""})

    assert result.returncode != 0
    assert calls(tools) == []


@pytest.mark.parametrize(
    "env",
    [{}, {"FAKE_DUMP_FAIL": "1"}, {"FAKE_RESTORE_FAIL": "1"}, {"FAKE_FAIL_SQL": "CREATE DATABASE"}],
)
def test_neither_secret_is_printed(tools: dict[str, Path], env: dict[str, str]) -> None:
    result = run(tools, **env)

    text = printed(result)
    assert LIVE_PASSWORD not in text
    assert TEMPLATE_PASSWORD not in text
    assert "pgbouncer." not in text
    assert "direct." not in text


def test_each_step_prints_one_line_with_the_utc_time(tools: dict[str, Path]) -> None:
    result = run(tools)

    lines = result.stdout.splitlines()
    assert len(lines) >= 6
    for line in lines:
        assert re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ ", line), line


def test_a_copy_stopped_by_its_time_limit_drops_incoming(tools: dict[str, Path]) -> None:
    # `timeout` signals the whole process group, as here.
    environ = {
        "PATH": f"{tools['bin']}{os.pathsep}{os.environ['PATH']}",
        "FAKE_STATE": str(tools["state"]),
        "FAKE_BEFORE": BEFORE,
        "FAKE_AFTER": AFTER,
        "FAKE_RESTORED": RESTORED,
        "FAKE_RESTORE_HANG": "1",
        "DATABASE_URL": POOLED,
        "TEMPLATE_PGPASSWORD": TEMPLATE_PASSWORD,
        "TEMPLATE_HOST": TEMPLATE_HOST,
        "SNAPSHOT_WORK": str(tools["work"]),
    }
    copy = subprocess.Popen(
        ["bash", str(SCRIPT)], env=environ, stdout=subprocess.PIPE, text=True, start_new_session=True
    )
    deadline = time.monotonic() + 30
    while not (tools["state"] / "restoring").exists():
        assert time.monotonic() < deadline, "the restore never started"
        assert copy.poll() is None, copy.communicate()
        time.sleep(0.1)
    os.killpg(copy.pid, signal.SIGTERM)
    out, _ = copy.communicate(timeout=30)

    assert copy.returncode != 0
    assert statements(tools)[-1] == "DROP DATABASE IF EXISTS incoming WITH (FORCE)"
    assert "signal" in out.splitlines()[-1]
