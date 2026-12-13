"""Import reports from an old Worker volume (RUNS_DIR/<job id>/report.md) into job_artifacts.

Usage: DATABASE_URL=<worker database> python -m deploy.railway.import_reports RUNS_DIR
Safe to re-run: an existing report is never overwritten.
"""
import re
import sys
import time
from pathlib import Path

import psycopg

REPORT_LIMIT = 2_000_000  # same limit the Worker applies to new reports


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    import os

    runs = Path(argv[1])
    imported = skipped = missing = too_large = 0
    with psycopg.connect(os.environ["DATABASE_URL"]) as c:
        jobs = {row[0] for row in c.execute("SELECT id FROM jobs")}
        for folder in sorted(runs.iterdir()):
            report = folder / "report.md"
            if not re.fullmatch(r"[0-9a-f]{32}", folder.name) or not report.is_file() or report.is_symlink():
                continue
            if folder.name not in jobs:
                missing += 1
                continue
            if report.stat().st_size > REPORT_LIMIT:
                too_large += 1
                continue
            cur = c.execute(
                "INSERT INTO job_artifacts VALUES (%s, 'report', %s, %s) ON CONFLICT (job_id, kind) DO NOTHING",
                (folder.name, report.read_bytes(), time.time()),
            )
            if cur.rowcount:
                imported += 1
            else:
                skipped += 1
    if too_large:
        print(f"too_large={too_large} (over {REPORT_LIMIT} bytes, not imported)", file=sys.stderr)
    print(f"imported={imported} skipped={skipped} missing_job={missing}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
