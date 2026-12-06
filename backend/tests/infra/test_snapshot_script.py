"""`infra/fly/snapshot.sh` copies the live database into the previews' template.

The real script is run with bash, with stand-ins for `psql`, `pg_dump`,
`pg_restore` and `pg_isready` first on its `PATH` (snapshot_stand_in.py). Each
records what it was called with and the password it was given, and answers as
the test asks. The live session's script is acted out: its counts are written
where `\\o` says and its `\\!` line runs the stand-in `pg_dump`. Nothing here
reaches a database.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "infra" / "fly" / "snapshot.sh"
STAND_IN = Path(__file__).resolve().parent / "snapshot_stand_in.py"

LIVE_PASSWORD = "s3cret-live-pass"
POOLED = f"postgresql://reader:{LIVE_PASSWORD}@pgbouncer.abc123.flympg.net/fieldclub?sslmode=require"
# What the tools are given: the direct address, with the password in PGPASSWORD instead.
DIRECT = "postgresql://reader@direct.abc123.flympg.net/fieldclub?sslmode=require"
TEMPLATE_PASSWORD = "t3mplate-pass"
TEMPLATE_HOST = "template.process.openantiquity-previews-db.internal"
TEMPLATE_WAKE = "openantiquity-previews-db.flycast"
STOP = "COPY (SELECT 1) TO PROGRAM ''pg_ctl stop -m fast --no-wait''"
# The backend of the lock's session, as the stand-in gives it.
LOCK_PID = "4242"

# The live tables' counts inside the dump's snapshot, and the copy's.
COUNTS = "findings|30\nrecords|1000\nuser_sessions|5\n"


@pytest.fixture
def tools(tmp_path: Path) -> dict[str, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    source = "#!/usr/bin/env python3\n" + STAND_IN.read_text()
    for name in ("pg_dump", "pg_restore", "psql", "pg_isready"):
        stand_in = bin_dir / name
        stand_in.write_text(source)
        stand_in.chmod(stand_in.stat().st_mode | stat.S_IXUSR)
    state = tmp_path / "state"
    state.mkdir()
    return {"bin": bin_dir, "state": state, "work": tmp_path / "work"}


def environment(tools: dict[str, Path], **env: str) -> dict[str, str]:
    return {
        "PATH": f"{tools['bin']}{os.pathsep}{os.environ['PATH']}",
        "HOME": os.environ.get("HOME", "/tmp"),
        "FAKE_STATE": str(tools["state"]),
        "FAKE_LIVE": COUNTS,
        "FAKE_RESTORED": COUNTS,
        "DATABASE_URL": POOLED,
        "TEMPLATE_PGPASSWORD": TEMPLATE_PASSWORD,
        "TEMPLATE_HOST": TEMPLATE_HOST,
        "TEMPLATE_WAKE": TEMPLATE_WAKE,
        "SNAPSHOT_WORK": str(tools["work"]),
        "SNAPSHOT_WAKE_SECONDS": "2",
        **env,
    }


def run(tools: dict[str, Path], **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT)],
        env=environment(tools, **env),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def calls(tools: dict[str, Path]) -> list[dict[str, Any]]:
    log = tools["state"] / "calls.jsonl"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines()]


def on_template(tools: dict[str, Path]) -> list[dict[str, Any]]:
    """Every call that reached the template's server, the knock on its private address among them."""
    return [call for call in calls(tools) if TEMPLATE_HOST in call["args"] or TEMPLATE_WAKE in call["args"]]


def statements(tools: dict[str, Path]) -> list[str]:
    """The SQL each `psql -c` on the template was given, in order."""
    return [call["args"][call["args"].index("-c") + 1] for call in on_template(tools) if "-c" in call["args"]]


def work(tools: dict[str, Path]) -> list[str]:
    """The statements but the stop."""
    return [statement for statement in statements(tools) if STOP not in statement]


def stops_sent(tools: dict[str, Path]) -> list[str]:
    return [statement for statement in statements(tools) if STOP in statement]


def stopped(tools: dict[str, Path]) -> bool:
    """Whether the template was stopped: a stop was sent and no other copy held the lock."""
    return (tools["state"] / "stopped").exists()


def printed(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


def last_line(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout.splitlines()[-1]


def assert_incoming_dropped_and_site_left(tools: dict[str, Path]) -> None:
    sql = work(tools)
    assert "CREATE DATABASE incoming" in sql
    assert sql[-1] == "DROP DATABASE IF EXISTS incoming WITH (FORCE)"
    assert not [statement for statement in sql if "RENAME" in statement]
    assert not [statement for statement in sql if statement.startswith("DROP DATABASE site")]
    assert stopped(tools)


def test_a_good_run_swaps_the_copy_in_and_stops_the_template(tools: dict[str, Path]) -> None:
    result = run(tools)

    assert result.returncode == 0, printed(result)
    sql = work(tools)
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
    assert "ALTER DATABASE site RENAME TO site_old; ALTER DATABASE incoming RENAME TO site" in sql[swap]
    assert sql[swap + 1 :] == ["DROP DATABASE site_old WITH (FORCE)"]
    # A clean stop writes a checkpoint, so a fork has no log to replay.
    assert STOP in statements(tools)[-1]
    assert len(stops_sent(tools)) == 1
    # It stops the template unless another session than its own holds the lock.
    assert f"pid <> {LOCK_PID}" in stops_sent(tools)[0]
    assert stopped(tools)
    restored = [call for call in calls(tools) if call["tool"] == "pg_restore"]
    assert len(restored) == 1
    assert restored[0]["args"][-1] == str(tools["work"] / "dump")
    assert TEMPLATE_HOST in restored[0]["args"]


def test_the_template_is_woken_after_the_dump_and_worked_on_by_its_own_name(tools: dict[str, Path]) -> None:
    result = run(tools)

    assert result.returncode == 0, printed(result)
    order = [call["tool"] for call in calls(tools) if call["tool"] in ("pg_dump", "pg_isready")]
    assert order[0] == "pg_dump"
    ready = [call for call in calls(tools) if call["tool"] == "pg_isready"]
    assert TEMPLATE_WAKE in ready[0]["args"]
    assert TEMPLATE_HOST in ready[-1]["args"]
    # The private address only wakes it: the proxy may cut a quiet connection.
    assert not [
        call for call in calls(tools) if call["tool"] != "pg_isready" and TEMPLATE_WAKE in call["args"]
    ]


def test_the_copy_holds_the_template_s_lock_for_the_whole_of_its_work(tools: dict[str, Path]) -> None:
    run(tools)

    sessions = [call for call in calls(tools) if "session" in call]
    assert len(sessions) == 1
    assert any("pg_try_advisory_lock" in line for line in sessions[0]["session"])
    assert TEMPLATE_HOST in sessions[0]["args"]
    assert sessions[0]["pgpassword"] == TEMPLATE_PASSWORD


def test_the_stamp_is_the_dump_s_time_in_utc(tools: dict[str, Path]) -> None:
    result = run(tools)

    assert result.returncode == 0, printed(result)
    comment = next(statement for statement in work(tools) if statement.startswith("COMMENT"))
    assert re.fullmatch(r"COMMENT ON DATABASE incoming IS 'dumped \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ'", comment)


def test_the_first_run_has_no_site_to_set_aside(tools: dict[str, Path]) -> None:
    result = run(tools, FAKE_SITE_EXISTS="0")

    assert result.returncode == 0, printed(result)
    sql = work(tools)
    swap = next(statement for statement in sql if "RENAME" in statement)
    assert "site_old" not in swap
    assert "ALTER DATABASE incoming RENAME TO site" in swap
    assert sql[-1] == swap


def test_the_counts_and_the_dump_share_one_snapshot(tools: dict[str, Path]) -> None:
    result = run(tools)

    assert result.returncode == 0, printed(result)
    live = [call for call in calls(tools) if call["tool"] == "psql" and DIRECT in call["args"]]
    assert len(live) == 1
    script = live[0]["script"]
    assert "REPEATABLE READ READ ONLY" in script
    assert "pg_export_snapshot()" in script
    assert script.index("pg_export_snapshot()") < script.index("\\i ") < script.index("\\!")
    dumped = [call for call in calls(tools) if call["tool"] == "pg_dump"]
    assert len(dumped) == 1
    args = dumped[0]["args"]
    assert "--snapshot=00000003-0000001B-1" in args
    assert args[args.index("-j") + 1] == "2"
    assert {"--no-owner", "--no-privileges", "-Fd"} <= set(args)
    assert "--exclude-extension=pg_stat_monitor" in args
    assert "--exclude-extension=pgaudit" in args


def test_both_sides_are_counted_by_the_same_statements(tools: dict[str, Path]) -> None:
    run(tools)

    scripts = [call for call in calls(tools) if call["tool"] == "psql" and "-f" in call["args"]]
    assert len(scripts) == 2
    counted = (tools["work"] / "counts.sql").read_text()
    assert "%I" in counted
    assert '"C"' in counted
    assert "\\gexec" in counted
    assert TEMPLATE_HOST in scripts[1]["args"]
    assert scripts[1]["args"][scripts[1]["args"].index("-f") + 1] == str(tools["work"] / "counts.sql")


def test_the_live_password_is_on_no_command_line(tools: dict[str, Path]) -> None:
    run(tools)

    for call in calls(tools):
        assert LIVE_PASSWORD not in json.dumps(call["args"])
        if call["tool"] == "pg_dump" or DIRECT in call["args"]:
            assert call["pgpassword"] == LIVE_PASSWORD
            assert DIRECT in call["args"]
        else:
            assert call["pgpassword"] in (TEMPLATE_PASSWORD, None)


@pytest.mark.parametrize("env", [{"FAKE_DUMP_FAIL": "1"}, {"FAKE_COUNT_FAIL": "live"}])
def test_a_failed_dump_or_count_touches_nothing_on_the_template(
    tools: dict[str, Path], env: dict[str, str]
) -> None:
    result = run(tools, **env)

    assert result.returncode != 0
    assert on_template(tools) == []
    assert "template is as it was" in last_line(result)


def test_a_failed_restore_drops_incoming_and_leaves_site(tools: dict[str, Path]) -> None:
    result = run(tools, FAKE_RESTORE_FAIL="1")

    assert result.returncode != 0
    assert_incoming_dropped_and_site_left(tools)
    assert "restore" in last_line(result)


@pytest.mark.parametrize(
    ("restored", "named"),
    [
        ("findings|30\nrecords|1000\n", "user_sessions"),
        ("findings|30\nrecords|1000\nnew_table|0\nuser_sessions|5\n", "new_table"),
        ("findings|31\nrecords|1000\nuser_sessions|5\n", "findings"),
    ],
    ids=["a table gone", "a table appeared", "a count differs"],
)
def test_a_copy_that_doesn_t_match_the_dump_s_counts_is_dropped(
    tools: dict[str, Path], restored: str, named: str
) -> None:
    result = run(tools, FAKE_RESTORED=restored)

    assert result.returncode != 0
    assert_incoming_dropped_and_site_left(tools)
    assert named in last_line(result)


def test_a_failed_swap_drops_incoming(tools: dict[str, Path]) -> None:
    result = run(tools, FAKE_FAIL_SQL="RENAME")

    assert result.returncode != 0
    assert work(tools)[-1] == "DROP DATABASE IF EXISTS incoming WITH (FORCE)"
    assert stopped(tools)


def test_a_failure_after_the_swap_leaves_the_new_site_in_place(tools: dict[str, Path]) -> None:
    result = run(tools, FAKE_FAIL_SQL="DROP DATABASE site_old WITH")

    assert result.returncode != 0
    sql = work(tools)
    swap = next(i for i, statement in enumerate(sql) if "RENAME" in statement)
    assert sql[swap + 1 :] == ["DROP DATABASE site_old WITH (FORCE)"]
    assert stopped(tools)
    assert "new copy is in place" in last_line(result)


def test_a_template_that_never_wakes_is_asked_to_stop_and_said_to_be_maybe_running(
    tools: dict[str, Path],
) -> None:
    # The knock may have started it, and nothing else would stop it.
    result = run(tools, FAKE_NEVER_READY="1")

    assert result.returncode != 0
    assert work(tools) == []
    assert len(stops_sent(tools)) == 1
    assert "may be left running" in result.stdout
    assert "age check" in result.stdout
    assert "didn't answer" in last_line(result)


def test_a_copy_that_doesn_t_get_the_lock_touches_nothing(tools: dict[str, Path]) -> None:
    result = run(tools, FAKE_LOCK_HELD="1")

    assert result.returncode != 0
    assert work(tools) == []
    # The stop it sends leaves the template running for the copy that holds the lock.
    assert not stopped(tools)
    assert "another copy is at work" in last_line(result)


def test_a_lock_that_couldn_t_be_asked_for_is_said_so(tools: dict[str, Path]) -> None:
    result = run(tools, FAKE_LOCK_SILENT="1")

    assert result.returncode != 0
    assert work(tools) == []
    assert stopped(tools)
    assert "couldn't be asked for" in last_line(result)
    assert "another copy" not in last_line(result)


def test_the_swap_runs_only_while_the_copy_still_holds_its_lock(tools: dict[str, Path]) -> None:
    run(tools)

    swap = next(statement for statement in work(tools) if "RENAME" in statement)
    check = swap.index("pg_locks")
    assert check < swap.index("RENAME")
    assert f"pid = {LOCK_PID}" in swap
    assert "granted" in swap


def test_a_copy_that_lost_its_lock_drops_nothing_more_and_leaves_the_template(tools: dict[str, Path]) -> None:
    result = run(tools, FAKE_LOCK_LOST="1")

    assert result.returncode != 0
    sql = work(tools)
    swap = next(i for i, statement in enumerate(sql) if "RENAME" in statement)
    assert sql[swap + 1 :] == []
    assert stops_sent(tools) == []
    assert "lost its lock" in last_line(result)


def test_the_stop_s_two_expected_messages_are_success(tools: dict[str, Path]) -> None:
    result = run(tools)

    assert result.returncode == 0, printed(result)
    assert "stopped the template" in printed(result)
    assert "unexpected" not in printed(result)


def test_an_unexpected_answer_to_the_stop_is_said(tools: dict[str, Path]) -> None:
    result = run(tools, FAKE_STOP="odd")

    assert result.returncode == 0, printed(result)
    assert re.search(r"Z the template's stop .*unexpected", result.stdout)


@pytest.mark.parametrize(
    "address",
    [
        f"postgresql://reader:{LIVE_PASSWORD}@direct.abc123.flympg.net/fieldclub",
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


@pytest.mark.parametrize("missing", ["TEMPLATE_PGPASSWORD", "TEMPLATE_HOST", "TEMPLATE_WAKE"])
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
    copy = subprocess.Popen(
        ["bash", str(SCRIPT)],
        env=environment(tools, FAKE_RESTORE_HANG="1"),
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    deadline = time.monotonic() + 30
    while not (tools["state"] / "restoring").exists():
        assert time.monotonic() < deadline, "the restore never started"
        assert copy.poll() is None, copy.communicate()
        time.sleep(0.1)
    os.killpg(copy.pid, signal.SIGTERM)
    out, _ = copy.communicate(timeout=30)

    assert copy.returncode != 0
    assert work(tools)[-1] == "DROP DATABASE IF EXISTS incoming WITH (FORCE)"
    assert stopped(tools)
    assert "signal" in out.splitlines()[-1]


def test_a_failed_copy_removes_its_dump(tools: dict[str, Path]) -> None:
    run(tools, FAKE_RESTORE_FAIL="1")

    assert not (tools["work"] / "dump").exists()


def test_a_backslash_in_the_live_password_reaches_the_dump_as_it_is(tools: dict[str, Path]) -> None:
    address = "postgresql://reader:a%5Cnb%40c\\x@pgbouncer.abc123.flympg.net/fieldclub"

    result = run(tools, DATABASE_URL=address)

    assert result.returncode == 0, printed(result)
    dumped = next(call for call in calls(tools) if call["tool"] == "pg_dump")
    assert dumped["pgpassword"] == "a\\nb@c\\x"


def test_the_copy_gives_way_to_a_migration_instead_of_holding_it_up_for_long(tools: dict[str, Path]) -> None:
    run(tools)

    live = next(call for call in calls(tools) if call["tool"] == "psql" and DIRECT in call["args"])
    assert "SET lock_timeout = '1min';" in live["script"]
    dumped = next(call for call in calls(tools) if call["tool"] == "pg_dump")
    assert "--lock-wait-timeout=60s" in dumped["args"]


# The test server, as conftest.py reaches it, in the form libpq takes.
SERVER = os.environ.get(
    "FIELDCLUB_TEST_SERVER_URL", "postgresql+psycopg://fieldclub:fieldclub@localhost:54329/fieldclub"
).replace("+psycopg", "")


def real_psql(database: str, *args: str) -> subprocess.CompletedProcess[str]:
    address = SERVER.rsplit("/", 1)[0] + "/" + database
    return subprocess.run(
        ["psql", "-X", "-At", "-v", "ON_ERROR_STOP=1", "-d", address, *args],
        capture_output=True,
        text=True,
        # Making and dropping a database waits for a checkpoint, which took over
        # a minute on a server several suites were using at once.
        timeout=300,
        check=False,
    )


@pytest.mark.skipif(shutil.which("psql") is None, reason="psql isn't on the path")
def test_the_counting_file_counts_a_real_database(tools: dict[str, Path]) -> None:
    """The counts the copy compares, made by real psql: a partitioned table and a name that needs quoting."""
    assert run(tools).returncode == 0
    counting = tools["work"] / "counts.sql"
    # Named as conftest.py names its databases, so a later session removes a leftover.
    name = f"fieldclub_test_{os.getpid()}_{secrets.token_hex(4)}"
    made = real_psql(SERVER.rsplit("/", 1)[1], "-c", f'CREATE DATABASE "{name}"')
    assert made.returncode == 0, made.stderr
    try:
        filled = real_psql(
            name,
            "-c",
            "CREATE TABLE findings (a int); INSERT INTO findings SELECT generate_series(1, 3); "
            'CREATE TABLE "Odd Name" (a int); INSERT INTO "Odd Name" VALUES (1); '
            "CREATE TABLE parted (a int) PARTITION BY RANGE (a); "
            "CREATE TABLE parted_low PARTITION OF parted FOR VALUES FROM (0) TO (10); "
            "INSERT INTO parted VALUES (1), (2); "
            "CREATE SCHEMA elsewhere; CREATE TABLE elsewhere.unseen (a int);",
        )
        assert filled.returncode == 0, filled.stderr
        listing = tools["work"] / "real.txt"

        counted = real_psql(name, "-v", f"out={listing}", "-f", str(counting))

        assert counted.returncode == 0, counted.stderr
        assert listing.read_text().splitlines() == ["Odd Name|1", "findings|3", "parted|2", "parted_low|2"]
    finally:
        # A drop that outlasts the limit mustn't fail a test that passed: the
        # next session's start removes a database of this name.
        with contextlib.suppress(subprocess.TimeoutExpired):
            real_psql(SERVER.rsplit("/", 1)[1], "-c", f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
