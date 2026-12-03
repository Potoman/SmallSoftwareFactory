import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN_BRANCH = "master"
BRANCH_PATTERN = re.compile(r"^REQ-[0-9]{3}-[a-z0-9]+(-[a-z0-9]+)*$")
FACTORY_BRANCH_PATTERN = re.compile(r"^factory-[a-z0-9]+(-[a-z0-9]+)*$")
CONFORM_BRANCH_PATTERN = re.compile(r"^conform-[a-z0-9]+(-[a-z0-9]+)*$")
FACTORY_DIR = ROOT / ".factory"
REPORT_DIR = FACTORY_DIR / "reports"
TESTED_FILE = FACTORY_DIR / "tested.txt"
CHECKPOINTS_FILE = FACTORY_DIR / "checkpoints.sqlite"
WORKTREE_ROOT = Path(os.environ.get("TMPDIR", "/tmp")) / "softwarefactory-worktrees"
MAX_STALE_RETRIES = 3
