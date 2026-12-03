"""The product repository, when it is not the factory repository itself (see "Product repository"
in CLAUDE.md)."""

import shutil

from .console import FactoryError
from .gitops import git
from .settings import MAIN_BRANCH, PRODUCT, ROOT, SEPARATE_PRODUCT

# The sections of the factory's CLAUDE.md that apply to a product. Its "Tech stack" is its own.
PRODUCT_SECTIONS = ("Environment", "Containers", "Requirement kinds", "Conventions", "Tech stack",
                    "Rules for all agents")

HEADER = f"""# {PRODUCT.name}

This repository is built by SoftwareFactory, a chain of agents, from the requirements written in \
`requirements/`. The factory (its orchestrator and its agents) lives in another repository: this file \
holds the factory rules that apply to this product, and the product's own "Tech stack".

Work only in this repository (or the worktree you are given). Never read the software of the \
SoftwareFactory repository (its code, tests, build and container files, requirements): this product \
is built from its own requirements alone.
"""


def sections(markdown: str) -> dict[str, str]:
    found, title = {}, None
    for line in markdown.splitlines():
        if line.startswith("## "):
            title = line[3:].strip()
            found[title] = []
        elif title:
            found[title].append(line)
    return {title: "\n".join(lines).strip() for title, lines in found.items()}


def product_rules() -> str:
    """The CLAUDE.md of a product: the factory rules that apply to it, taken from the factory's
    CLAUDE.md, with a "Tech stack" left for the product's first requirements to fill in."""
    factory_rules = sections((ROOT / "CLAUDE.md").read_text())
    parts = [HEADER]
    for title in PRODUCT_SECTIONS:
        body = factory_rules[title]
        if title == "Tech stack":
            body = "\n".join(line for line in body.splitlines() if line.startswith(">"))
        parts.append(f"## {title}\n\n{body}\n")
    return "\n".join(parts)


def init_product() -> None:
    if not SEPARATE_PRODUCT:
        raise FactoryError("No separate product repository is configured in .factory/config.json.")
    if PRODUCT.exists() and (not PRODUCT.is_dir() or any(PRODUCT.iterdir())):
        raise FactoryError(f"{PRODUCT} already exists and is not an empty folder.")
    PRODUCT.mkdir(parents=True, exist_ok=True)
    initialize = git("init", "-q", "-b", MAIN_BRANCH, cwd=PRODUCT)
    if initialize.returncode != 0:
        raise FactoryError(f"git init failed in {PRODUCT}:\n{initialize.stderr}")
    (PRODUCT / "requirements").mkdir()
    shutil.copyfile(ROOT / "requirements" / "_TEMPLATE.md", PRODUCT / "requirements" / "_TEMPLATE.md")
    (PRODUCT / ".gitignore").write_text(
        "# SoftwareFactory runtime (agent reports, tested-branch log, saved pauses)\n.factory/\n")
    (PRODUCT / "CLAUDE.md").write_text(product_rules())
    git("add", "requirements/_TEMPLATE.md", ".gitignore", "CLAUDE.md", cwd=PRODUCT)
    commit = git("commit", "-q", "-m", "Initial commit: SoftwareFactory product", cwd=PRODUCT)
    if commit.returncode != 0:
        raise FactoryError(f"git commit failed in {PRODUCT}:\n{commit.stderr}")
