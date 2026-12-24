"""CLI entrypoint for Cavalier Console (`python3 -m cavalier.console`)."""

from __future__ import annotations

from .server import main

if __name__ == "__main__":
    raise SystemExit(main())
