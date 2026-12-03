"""The product repository, when it is not the factory repository itself (see "Product repository"
in CLAUDE.md)."""

from .console import FactoryError
from .gitops import git, git_ok
from .settings import MAIN_BRANCH, PRODUCT, ROOT, SEPARATE_PRODUCT

# The sections of the factory's CLAUDE.md that apply to a product. Its "Tech stack" is not one of them.
PRODUCT_SECTIONS = ("Environment", "Containers", "Requirement kinds", "Conventions", "Rules for all agents")

HEADER = f"""# Factory rules for the product {PRODUCT.name}

You work in a product repository built by SoftwareFactory, from the requirements written in its \
`requirements/`. The factory (its orchestrator, its agents and these rules) lives in another \
repository, and gives you these rules with your instructions:

- This repository holds only its requirements (`requirements/REQ-*.md`) and the software built for \
them. Never write or commit a file of the factory in it: no `CLAUDE.md`, no requirement template, \
nothing of the factory's runtime.
- It has no `CLAUDE.md`: wherever your instructions mention `CLAUDE.md`, they mean the rules below.
- Its "Tech stack" is defined by its `kind: constraint` requirements, and then by the build files of \
the code already written.
- Never read the software of the SoftwareFactory repository (its code, tests, build and container \
files, requirements): this product is built from its own requirements alone.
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
    """What the agents working on a separate product are given with their instructions: the factory
    rules that apply to it, from the factory's CLAUDE.md, and the requirement template."""
    factory_rules = sections((ROOT / "CLAUDE.md").read_text())
    parts = [HEADER]
    for title in PRODUCT_SECTIONS:
        parts.append(f"## {title}\n\n{factory_rules[title]}\n")
    template = (ROOT / "requirements" / "_TEMPLATE.md").read_text().strip()
    parts.append(f"## Requirement template\n\n````markdown\n{template}\n````\n")
    return "\n".join(parts)


def init_product() -> None:
    """git init on master and one empty commit, in a missing or empty folder, or in a git repository
    without any commit."""
    if not SEPARATE_PRODUCT:
        raise FactoryError("No separate product repository is configured in .factory/config.json.")
    uncommitted_repo = (PRODUCT / ".git").exists() and not git_ok("rev-parse", "--verify", "--quiet", "HEAD",
                                                                    cwd=PRODUCT)
    if uncommitted_repo:
        initialize = git("symbolic-ref", "HEAD", f"refs/heads/{MAIN_BRANCH}", cwd=PRODUCT)
    elif PRODUCT.exists() and (not PRODUCT.is_dir() or any(PRODUCT.iterdir())):
        raise FactoryError(f"{PRODUCT} already exists and is neither an empty folder "
                           "nor a git repository without any commit.")
    else:
        PRODUCT.mkdir(parents=True, exist_ok=True)
        initialize = git("init", "-q", "-b", MAIN_BRANCH, cwd=PRODUCT)
    if initialize.returncode != 0:
        raise FactoryError(f"git init failed in {PRODUCT}:\n{initialize.stderr}")
    commit = git("commit", "-q", "--allow-empty", "-m", "Initial commit", cwd=PRODUCT)
    if commit.returncode != 0:
        raise FactoryError(f"git commit failed in {PRODUCT}:\n{commit.stderr}")
