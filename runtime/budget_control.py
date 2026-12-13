"""Live budget changes for a running scan.

The Worker writes one JSON line per change, {"max_budget_usd": <float>}, to the scan's stdin.
Only the Worker holds the write end of that pipe, so nothing inside the scan can raise its own
limit. The scan keeps Strix's "stop" policy: at the limit it still winds down and writes its report.
"""
import asyncio
import json
import math
import sys
import threading


def _limit(line):
    try:
        value = float(json.loads(line)["max_budget_usd"])
    except (ValueError, TypeError, KeyError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def install(cli_module, *, stream=None):
    """Wrap cli_module.run_strix_scan so lines on stream set the running scan's budget."""
    original = cli_module.run_strix_scan
    stream = stream or sys.stdin

    async def run_strix_scan(**kwargs):
        coordinator = kwargs.get("coordinator")
        loop = asyncio.get_running_loop()

        def read():
            for line in stream:
                if (value := _limit(line)) is None or coordinator is None:
                    continue
                future = asyncio.run_coroutine_threadsafe(coordinator.resume_budget(max_budget_usd=value), loop)
                try:
                    future.result(10)
                    print(f"Budget raised to {value:g}", flush=True)
                except Exception:
                    print("Budget change could not be applied", flush=True)

        threading.Thread(target=read, name="budget-control", daemon=True).start()
        return await original(**kwargs)

    cli_module.run_strix_scan = run_strix_scan
