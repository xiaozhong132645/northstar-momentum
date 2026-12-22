"""Offline sandbox entrypoint: submit the signed bind receipt only."""

import os
import shutil
from pathlib import Path


def main():
    source = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    out = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source / "PREDICTED.json", out / "PREDICTED.json")


if __name__ == "__main__":
    main()
