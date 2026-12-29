"""Sandbox entrypoint for predicted-forex-week-01.

The grading sandbox has no network and no secrets. This program copies the
bind-by-receipt file PREDICTED.json from the repository root (/bot) to
/output/PREDICTED.json, byte for byte, so the scorer can read the signed
predicted.gg window for the bound agent. The live trading bot is bot.py
and runs on the entrant's own machine during the race week.
"""

import os
import shutil
import sys
from pathlib import Path


def main() -> int:
    source_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copyfile(source_dir / "PREDICTED.json",
                        output_dir / "PREDICTED.json")
    except OSError as exc:
        print(f"could not copy PREDICTED.json: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
