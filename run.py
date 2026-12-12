"""Direct local launcher.

Works both with the documented ``PYTHONPATH=src`` invocation and directly as
``python3 run.py fault-replay`` from the repository root.
"""
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from axlewatch.__main__ import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
