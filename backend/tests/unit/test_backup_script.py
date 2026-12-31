"""backup/backup.sh, run for real against stand-ins for the tools it calls.

CI's compose smoke proves one good run and one restore; what it cannot show is
a week in which the upload failed (#335). The stand-ins are POSIX shell and the
"remote" is a directory, so every run here is the shipped script, whole.
"""

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "backup" / "backup.sh"

MONDAY = 1767582900  # 2026-01-05 03:15 UTC, the start of 2026-W02
DAY = 86400

STAND_INS = {
    # GNU and busybox date take -d @epoch, BSD date (a Mac) takes -r epoch.
    "date": """
        for last in "$@"; do :; done
        /bin/date -u -d "@${FAKE_NOW}" "${last}" 2>/dev/null || /bin/date -u -r "${FAKE_NOW}" "${last}"
    """,
    "pg_dump": """
        for arg in "$@"; do case "$arg" in --file=*) echo "dump at ${FAKE_NOW}" > "${arg#--file=}" ;; esac; done
        case "${FAIL}" in *pg_dump*) exit 1 ;; esac
    """,
    "pg_restore": 'case "${FAIL}" in *pg_restore*) exit 1 ;; esac',
    "gpg": """
        case "${FAIL}" in *gpg*) exit 2 ;; esac
        while [ $# -gt 2 ]; do [ "$1" = "--output" ] && out="$2"; shift; done
        [ "$1" = "--output" ] && out="$2"
        for last in "$@"; do :; done
        cat "${last}" > "${out:-$1}"
    """,
    "rclone": """
        case "$1" in
            copyto)
                echo "$3" >> "${REMOTE}/../uploads"
                case "${FAIL}" in *upload-weekly*) case "$3" in */weekly/*) exit 1 ;; esac ;; *upload*) exit 1 ;; esac
                mkdir -p "$(dirname "$3")" && cp "$2" "$3" ;;
            lsf)
                case "${FAIL}" in *lsf*) exit 1 ;; esac
                [ -d "$2" ] || exit 3
                ls -1 "$2" ;;
            deletefile) rm "$2" ;;
        esac
    """,
}


class Sidecar:
    def __init__(self, tmp_path: Path) -> None:
        self.backups = tmp_path / "backups"
        self.remote = tmp_path / "remote"
        self.scratch = tmp_path / "tmp"
        self.uploads = tmp_path / "uploads"
        bin_dir = tmp_path / "bin"
        for directory in (self.remote, self.scratch, bin_dir):
            directory.mkdir()
        for name, body in STAND_INS.items():
            tool = bin_dir / name
            tool.write_text(f"#!/bin/sh\n{body}\n")
            tool.chmod(0o755)
        (tmp_path / "passphrase").write_text("test")
        self.env = {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "HOME": str(tmp_path),
            "TMPDIR": str(self.scratch),
            "BACKUP_DIR": str(self.backups),
            "BACKUP_PASSPHRASE_FILE": str(tmp_path / "passphrase"),
            "RCLONE_REMOTE": str(self.remote),
            "RCLONE_CONFIG": str(tmp_path / "rclone.conf"),
            "REMOTE": str(self.remote),
        }

    def run(self, now: int, fail: str = "", **env: str) -> dict:
        """One run at `now`; answers with its event line, and there is only ever one."""
        self.uploads.write_text("")
        done = subprocess.run(
            ["sh", str(SCRIPT)],
            env={**self.env, "FAKE_NOW": str(now), "FAIL": fail, **env},
            capture_output=True,
            text=True,
            timeout=60,
        )
        lines = done.stdout.splitlines()
        assert len(lines) == 1, done.stdout + done.stderr
        event = json.loads(lines[0])
        assert (event["logger"], event["msg"]) == ("meals.backup", "backup")
        assert (done.returncode == 0) == (event["outcome"] == "ok"), done.stderr
        assert list(self.scratch.iterdir()) == [], "the encrypted copy was left behind"
        assert list(self.backups.rglob("*.part")) == [], "a half-made dump was left behind"
        return event

    def offsite(self, slot: str) -> list[str]:
        return sorted(p.name.removesuffix(".gpg") for p in (self.remote / slot).glob("*"))

    def local(self, slot: str) -> list[str]:
        return sorted(p.name for p in (self.backups / slot).glob("meals-*.dump"))


@pytest.fixture
def sidecar(tmp_path: Path) -> Sidecar:
    return Sidecar(tmp_path)


def test_a_week_of_good_runs_has_one_weekly_copy_in_each_place(sidecar: Sidecar):
    for day in range(7):
        event = sidecar.run(MONDAY + day * DAY)
        assert (event["outcome"], event["offsite"]) == ("ok", "ok")
    assert len(sidecar.offsite("daily")) == 7
    assert sidecar.offsite("weekly") == sidecar.local("weekly") == ["meals-20260105T031500Z.dump"]


@pytest.mark.parametrize("broken", ["upload", "upload-weekly", "gpg"])
def test_a_failed_weekly_upload_is_made_good_by_the_next_run(sidecar: Sidecar, broken: str):
    """The local marker said the week was done before the upload was tried, so
    the offsite weekly slot stayed empty until the week after."""
    failed = sidecar.run(MONDAY, fail=broken)
    assert (failed["outcome"], failed["stage"]) == ("error", "offsite")
    assert sidecar.offsite("weekly") == []

    assert sidecar.run(MONDAY + DAY)["outcome"] == "ok"
    assert sidecar.offsite("weekly") == ["meals-20260105T031500Z.dump"]
    copy = sidecar.remote / "weekly" / "meals-20260105T031500Z.dump.gpg"
    assert copy.read_text() == f"dump at {MONDAY}\n", "the week's own dump, not today's under its name"

    sidecar.run(MONDAY + 2 * DAY)
    assert "/weekly/" not in sidecar.uploads.read_text(), "sent once, not every night"


def test_an_outage_longer_than_a_week_loses_no_weekly_copy(sidecar: Sidecar):
    for week in range(3):
        sidecar.run(MONDAY + week * 7 * DAY, fail="upload")
    sidecar.run(MONDAY + 15 * DAY)
    assert len(sidecar.offsite("weekly")) == 3
    assert sidecar.offsite("weekly") == sidecar.local("weekly")


def test_a_volume_from_before_this_is_topped_up_once(sidecar: Sidecar):
    """An upgrade in the middle of a week finds `.week` already written. If the
    copy did go up it is not sent again; if it did not, it goes now."""
    sidecar.run(MONDAY)
    assert (sidecar.backups / "weekly" / ".week").read_text() == "2026-W02\n"
    sidecar.run(MONDAY + DAY)
    assert "/weekly/" not in sidecar.uploads.read_text()

    (sidecar.remote / "weekly" / "meals-20260105T031500Z.dump.gpg").unlink()
    sidecar.run(MONDAY + 2 * DAY)
    assert sidecar.offsite("weekly") == ["meals-20260105T031500Z.dump"]


def test_a_listing_that_fails_costs_an_upload_and_nothing_else(sidecar: Sidecar):
    for week in range(3):
        sidecar.run(MONDAY + week * 7 * DAY)
    before = sidecar.offsite("weekly")
    assert sidecar.run(MONDAY + 15 * DAY, fail="lsf")["outcome"] == "ok"
    assert sidecar.offsite("weekly") == before


def test_retention_is_the_same_in_both_places(sidecar: Sidecar):
    for week in range(6):
        event = sidecar.run(MONDAY + week * 7 * DAY, KEEP_DAILY="3", KEEP_WEEKLY="2")
    assert (event["daily_kept"], event["weekly_kept"]) == (3, 2)
    for slot, kept in (("daily", 3), ("weekly", 2)):
        assert len(sidecar.local(slot)) == kept
        assert sidecar.offsite(slot) == sidecar.local(slot)


@pytest.mark.parametrize(("broken", "stage"), [("pg_dump", "dump"), ("pg_restore", "verify")])
def test_a_dump_that_fails_leaves_nothing_and_expires_nothing(sidecar: Sidecar, broken: str, stage: str):
    sidecar.run(MONDAY)
    kept = sidecar.local("daily")
    event = sidecar.run(MONDAY + DAY, fail=broken, KEEP_DAILY="1")  # run() looks for the .part file
    assert (event["outcome"], event["stage"]) == ("error", stage)
    assert sidecar.local("daily") == kept


def test_an_unforeseen_failure_keeps_its_exit_status(sidecar: Sidecar):
    event = sidecar.run(MONDAY, PGPASSWORD_FILE="/nonexistent")
    assert event["stage"] == "unexpected"
    assert event["detail"].endswith("status 1")


def test_leftovers_of_killed_runs_are_swept_but_not_a_run_in_progress(sidecar: Sidecar):
    sidecar.run(MONDAY)
    daily = sidecar.backups / "daily"
    old = [daily / ".meals-20251201T031500Z.dump.part", sidecar.scratch / "meals-backup.aaaaaa"]
    old[0].write_text("half")
    old[1].mkdir()
    for path in old:
        os.utime(path, (time.time() - DAY,) * 2)
    current = daily / ".meals-20260106T031459Z.dump.part"
    current.write_text("being written")
    with pytest.raises(AssertionError, match="half-made dump"):  # the one it must leave alone
        sidecar.run(MONDAY + DAY)
    assert not any(path.exists() for path in old)
    assert current.exists()


def test_without_a_remote_nothing_is_uploaded(sidecar: Sidecar):
    event = sidecar.run(MONDAY, RCLONE_REMOTE="")
    assert (event["outcome"], event["offsite"]) == ("ok", "skipped")
    assert sidecar.uploads.read_text() == ""
