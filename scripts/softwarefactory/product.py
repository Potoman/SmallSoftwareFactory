"""The rules the agents working on the product are given with their instructions."""

from .settings import ROOT


def product_rules() -> str:
    """rules.md, followed by the requirement template."""
    template = (ROOT / "requirements" / "_TEMPLATE.md").read_text().strip()
    return f"{(ROOT / 'rules.md').read_text().strip()}\n\n## Requirement template\n\n````markdown\n{template}\n````\n"
