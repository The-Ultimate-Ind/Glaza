"""Backward-compatible wrapper for `glaza serve --read-only`."""
from __future__ import annotations

import sys

from glaza.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["serve", "--read-only", *sys.argv[1:]]))
