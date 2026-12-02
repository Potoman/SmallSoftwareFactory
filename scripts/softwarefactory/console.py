import sys


class FactoryError(Exception):
    """Usage or environment error: the orchestrator stops with exit code 2."""


if sys.stdout.isatty():
    CYAN, GREEN, RED, DIM, RESET = "\033[36m", "\033[32m", "\033[31m", "\033[2m", "\033[0m"
else:
    CYAN = GREEN = RED = DIM = RESET = ""


def step(text: str) -> None:
    print(f"\n{CYAN}=== {text} ==={RESET}", flush=True)


def ok(text: str) -> None:
    print(f"{GREEN}[OK]   {text}{RESET}", flush=True)


def ko(text: str) -> None:
    print(f"{RED}[KO]   {text}{RESET}", flush=True)


def info(text: str) -> None:
    print(f"{DIM}{text}{RESET}", flush=True)


def error(text: str) -> None:
    print(f"{RED}ERROR: {text}{RESET}", file=sys.stderr, flush=True)
