"""jobscan: weekly scanner for photonic device-design roles.

Python does the mechanical work (fetch, dedupe, filter, re-check, build the
page). Claude does the judgement (rating new postings) via the /scan command.
Standard library only, so the scheduled run never depends on installs.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
DATA = ROOT / "data"
RUNS = DATA / "runs"
SITE = ROOT / "site"
