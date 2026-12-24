"""CLI helper to configure the salted PBKDF2 PIN file safely."""

from __future__ import annotations

import getpass
import sys

from ..core.config import CavalierConfig
from ..core.router import PinGate


def main() -> int:
    cfg = CavalierConfig.from_env()
    gate = PinGate(cfg.pin_file)
    pin = getpass.getpass("Enter new Cavalier PIN (min 4 chars): ").strip()
    if len(pin) < 4:
        print("PIN must be at least 4 characters.", file=sys.stderr)
        return 1
    confirm = getpass.getpass("Confirm PIN: ").strip()
    if pin != confirm:
        print("PIN mismatch.", file=sys.stderr)
        return 1
    gate.set_pin(pin)
    print(f"PIN written securely to {cfg.pin_file} (0600).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
