import hashlib
import os
import re
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN_BRANCH = "master"
BRANCH_PATTERN = re.compile(r"^REQ-[0-9]{3,}-[a-z0-9]+(-[a-z0-9]+)*$")
MAX_STALE_RETRIES = 3

# The product is the git repository factory.sh was started from.
PRODUCT = Path(os.environ.get("SF_PRODUCT") or Path.cwd()).resolve()
PRODUCT_ID = f"{PRODUCT.name}-{hashlib.sha256(str(PRODUCT).encode()).hexdigest()[:8]}"

# Nothing is written in the plugin (Claude Code may replace its folder) nor in the product (it holds only
# its requirements and its software): the runtime state of each product has a folder of its own.
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "softwarefactory" / PRODUCT_ID
REPORT_DIR = STATE_DIR / "reports"
BOARD_DIR = STATE_DIR / "board"
LOCK_FILE = STATE_DIR / "pipeline.lock"
TESTED_FILE = STATE_DIR / "tested.txt"
CHECKPOINTS_FILE = STATE_DIR / "checkpoints.sqlite"
# short: on Windows, a path is limited to 260 characters, and the product's own build folders come on top
WORKTREE_ROOT = Path(tempfile.gettempdir()) / "sf-worktrees" / PRODUCT_ID
