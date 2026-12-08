"""Starts and stops the dashboard (dashboard/), a board of the product's requirements served on
localhost by a container. The container only reads the product and its runtime state (STATE_DIR),
both mounted read-only, and keeps running once started: it is removed when it is stopped."""

import hashlib
import shutil
import subprocess
import time
import urllib.request

from .console import FactoryError, info, ok
from .settings import PRODUCT, ROOT, STATE_DIR

SOURCE = ROOT / "dashboard"
LABEL = "sf.dashboard=1"
DEFAULT_PORT = 8085


def engine() -> str:
    found = shutil.which("docker") or shutil.which("podman")
    if not found:
        raise FactoryError("The dashboard runs in a container: Docker or Podman is required.")
    return found


def image_tag() -> str:
    """Tagged with a hash of its sources, so that the image is built once per version of the factory."""
    digest = hashlib.sha256()
    for path in sorted(SOURCE.rglob("*")):
        relative = path.relative_to(SOURCE)
        if path.is_file() and relative.parts[0] not in ("node_modules", "dist"):
            digest.update(str(relative).encode() + b"\0" + path.read_bytes())
    return f"sf-dashboard:{digest.hexdigest()[:12]}"


def container_name(port: int) -> str:
    return f"sf-dashboard-{port}"


def stop_hint(port: int) -> str:
    return "factory.sh dashboard stop" + ("" if port == DEFAULT_PORT else f" --port {port}")


def start(port: int) -> None:
    """Replaces the dashboard already served on this port, whatever its product."""
    docker = engine()
    subprocess.run([docker, "rm", "-f", container_name(port)], capture_output=True)
    tag = image_tag()
    if subprocess.run([docker, "image", "inspect", tag], capture_output=True).returncode != 0:
        info(f"Building the dashboard image {tag} (once per version of the factory)...")
        if subprocess.run([docker, "build", "--label", LABEL, "-t", tag, str(SOURCE)]).returncode != 0:
            raise FactoryError("Cannot build the dashboard image.")
        previous = subprocess.run(
            [docker, "images", "--filter", f"label={LABEL}", "--format", "{{.Repository}}:{{.Tag}}"],
            capture_output=True, text=True,
        ).stdout.split()
        for ref in previous:
            if ref != tag and "<none>" not in ref:
                # fails, and keeps the image, while a dashboard on another port still uses it
                subprocess.run([docker, "rmi", ref], capture_output=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    run = subprocess.run(
        [docker, "run", "-d", "--rm", "--init", "--name", container_name(port),
         "-p", f"127.0.0.1:{port}:{DEFAULT_PORT}",
         "-v", f"{PRODUCT}:/product:ro", "-v", f"{STATE_DIR}:/state:ro",
         "-e", f"SF_PRODUCT_NAME={PRODUCT.name}", tag],
        capture_output=True, text=True,
    )
    if run.returncode != 0:
        raise FactoryError(f"Cannot start the dashboard:\n{run.stderr.strip()}")
    wait_until_served(port)
    ok(f"Dashboard of {PRODUCT}: http://localhost:{port}")
    info(f"It runs until you stop it: {stop_hint(port)}")


def wait_until_served(port: int) -> None:
    no_proxy = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(50):
        try:
            no_proxy.open(f"http://localhost:{port}/api/board", timeout=1).close()
            return
        except OSError:
            time.sleep(0.2)
    raise FactoryError(f"The dashboard does not answer on port {port}.")


def stop(port: int) -> None:
    docker = engine()
    # checked first: rm -f succeeds as well when there is no such container
    if subprocess.run([docker, "container", "inspect", container_name(port)], capture_output=True).returncode != 0:
        info(f"No dashboard was running on port {port}.")
        return
    subprocess.run([docker, "rm", "-f", container_name(port)], capture_output=True)
    ok(f"Dashboard on port {port} stopped.")
