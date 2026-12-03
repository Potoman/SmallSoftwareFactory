import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN_BRANCH = "master"
BRANCH_PATTERN = re.compile(r"^REQ-[0-9]{3}-[a-z0-9]+(-[a-z0-9]+)*$")
FACTORY_BRANCH_PATTERN = re.compile(r"^factory-[a-z0-9]+(-[a-z0-9]+)*$")
CONFORM_BRANCH_PATTERN = re.compile(r"^conform-[a-z0-9]+(-[a-z0-9]+)*$")
CONFIG_FILE = ROOT / ".factory" / "config.json"
MAX_STALE_RETRIES = 3


def product_root() -> Path:
    """The repository the requirement pipelines build: the "product" of .factory/config.json
    (relative to ROOT, or absolute), or the factory repository itself."""
    if not CONFIG_FILE.is_file():
        return ROOT
    try:
        product = json.loads(CONFIG_FILE.read_text()).get("product")
        return (ROOT / product).resolve() if product else ROOT
    except (ValueError, AttributeError, TypeError) as exc:
        print(f"ERROR: invalid {CONFIG_FILE}: {exc}", file=sys.stderr)
        sys.exit(2)


PRODUCT = product_root()
SEPARATE_PRODUCT = PRODUCT != ROOT
# A separate product holds only its requirements and its software: its runtime state stays in the
# factory repository, in a folder of its own so that two products never mix.
STATE_DIR = ROOT / ".factory" / "products" / PRODUCT.name if SEPARATE_PRODUCT else ROOT / ".factory"

TESTED_FILE = STATE_DIR / "tested.txt"
CHECKPOINTS_FILE = STATE_DIR / "checkpoints.sqlite"
WORKTREE_ROOT = Path(os.environ.get("TMPDIR", "/tmp")) / "softwarefactory-worktrees"
if SEPARATE_PRODUCT:
    WORKTREE_ROOT /= f"{PRODUCT.name}-{hashlib.sha256(str(PRODUCT).encode()).hexdigest()[:8]}"


def report_dir(repo: Path) -> Path:
    """repo: the factory repository, or the product whose runtime state is STATE_DIR."""
    return (ROOT / ".factory" if repo == ROOT else STATE_DIR) / "reports"
