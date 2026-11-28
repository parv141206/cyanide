"""Entry point: ``python -m cyanide [file.pdf]``."""

import sys


def main() -> int:
    from .ui.application import run
    return run(sys.argv)


if __name__ == "__main__":  # guard required: render workers use multiprocessing "spawn"
    sys.exit(main())
