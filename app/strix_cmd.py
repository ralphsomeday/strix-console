"""The Strix command line for one assessment, and the skills the installed Strix offers."""
from __future__ import annotations

import os
from pathlib import Path

from .common import ScanInput


def skills_root() -> Path:
    if os.environ.get("STRIX_SKILLS_ROOT"):
        return Path(os.environ["STRIX_SKILLS_ROOT"])
    try:
        import strix  # available in the Worker image's controller environment when Strix is importable
        return Path(strix.__file__).parent / "skills"
    except ImportError:
        return Path("/nonexistent")


def available_skills(root: Path | None = None) -> list[str]:
    root = root or skills_root()
    if not root.is_dir():
        return []
    return sorted(f"{p.parent.name}/{p.stem}" for p in root.glob("*/*.md")
                  if p.parent.name != "scan_modes" and not p.is_symlink())


def build_strix_command(scan: ScanInput, *, executable: str, instruction_file: Path | None, source: Path | None) -> list[str]:
    cmd = [executable, "-n"]
    for target in scan.targets:
        cmd += ["--target", target]
    if source is not None:
        cmd += ["--target", str(source)]
    cmd += ["--scan-mode", scan.mode, "--max-budget", str(scan.budget_usd), "--max-turns", str(scan.max_turns)]
    if instruction_file is not None:
        cmd += ["--instruction-file", str(instruction_file)]
    if scan.skills:
        cmd += ["--skills", ",".join(s.split("/", 1)[1] for s in scan.skills)]
    return cmd
