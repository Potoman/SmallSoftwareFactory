import hashlib
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN_BRANCH = "master"
BRANCH_PATTERN = re.compile(r"^REQ-[0-9]{3,}-[a-z0-9]+(-[a-z0-9]+)*$")
MAX_STALE_RETRIES = 3

# The product is the git repository factory.sh was started from.
PRODUCT = Path(os.environ.get("SF_PRODUCT") or Path.cwd()).resolve()
PRODUCT_ID = f"{PRODUCT.name}-{hashlib.sha256(str(PRODUCT).encode()).hexdigest()[:8]}"

# Nothing is written in the plugin (Claude Code may replace its folder), and the product commits only its
# requirements and its software: the runtime state of each product has a folder of its own.
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "softwarefactory" / PRODUCT_ID
REPORT_DIR = STATE_DIR / "reports"
BOARD_DIR = STATE_DIR / "board"
LOCK_DIR = STATE_DIR / "locks"
TESTED_FILE = STATE_DIR / "tested.txt"
CHECKPOINTS_FILE = STATE_DIR / "checkpoints.sqlite"
# The worktrees, in the product, ignored by git (.git/info/exclude): one for each requirement in progress, on
# its branch, and the temporary ones of the tests.
FACTORY_DIR = ".factory"
WORKTREE_ROOT = PRODUCT / FACTORY_DIR / "worktree"
