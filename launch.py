"""Windows packaging entry point for Classflow Agent."""

from __future__ import annotations

import sys

from src.main import main


if __name__ == "__main__":
    if len(sys.argv) == 1:
        sys.argv.append("ui")
    main()
