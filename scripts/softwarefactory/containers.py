import hashlib
import shutil
import subprocess

from .console import info
from .settings import MAIN_BRANCH, PRODUCT


def cleanup_images() -> None:
    """Removes every image the agents built (label sf.factory=1), except the toolchain image of the
    Dockerfile on the product's master (sf-toolchain:<hash>), then the dangling ones. See "Containers" in
    CLAUDE.md. Does nothing when no container engine is usable; never fails the pipeline."""
    engine = shutil.which("docker") or shutil.which("podman")
    if not engine:
        return
    if subprocess.run([engine, "info"], capture_output=True).returncode != 0:
        info("No usable container engine: image cleanup skipped.")
        return
    keep = ""
    dockerfile = subprocess.run(["git", "show", f"{MAIN_BRANCH}:Dockerfile"], cwd=PRODUCT, capture_output=True)
    if dockerfile.returncode == 0:
        keep = "sf-toolchain:" + hashlib.sha256(dockerfile.stdout).hexdigest()[:12]
    images = subprocess.run(
        [engine, "images", "--filter", "label=sf.factory=1", "--format", "{{.Repository}}:{{.Tag}}"],
        capture_output=True, text=True,
    ).stdout.splitlines()
    for ref in images:
        if not ref or "<none>" in ref or ref == keep:
            continue
        if subprocess.run([engine, "rmi", "-f", ref], capture_output=True).returncode == 0:
            info(f"   removed image {ref}")
    subprocess.run([engine, "image", "prune", "-f", "--filter", "label=sf.factory=1"], capture_output=True)
