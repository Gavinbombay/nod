#!/usr/bin/env python3
"""Set a custom 4-10 digit operator PIN for Cavalier MFD without echoing it."""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

PIN_JSON = Path(os.environ.get("CAVALIER_PIN_FILE", "data/config/pin.json"))
PIN_REF = Path(os.environ.get("CAVALIER_PIN_REF_FILE", "data/operator_pin.txt"))
ITERATIONS = 200_000


def main() -> int:
    pin1 = getpass.getpass("New Cavalier PIN (4-10 digits): ").strip()
    if not (pin1.isdigit() and 4 <= len(pin1) <= 10):
        print("Error: PIN must be 4 to 10 digits.", file=sys.stderr)
        return 1
    pin2 = getpass.getpass("Confirm Cavalier PIN: ").strip()
    if pin1 != pin2:
        print("Error: PINs did not match.", file=sys.stderr)
        return 1

    salt_hex = secrets.token_hex(16)
    hash_hex = hashlib.pbkdf2_hmac("sha256", pin1.encode("utf-8"), bytes.fromhex(salt_hex), ITERATIONS, dklen=32).hex()
    session_secret = secrets.token_hex(32)
    if PIN_JSON.is_file():
        try:
            old = json.loads(PIN_JSON.read_text(encoding="utf-8"))
            session_secret = old.get("session_secret") or session_secret
        except Exception:
            pass

    payload = {
        "algorithm": "pbkdf2_hmac_sha256",
        "iterations": ITERATIONS,
        "salt_hex": salt_hex,
        "hash_hex": hash_hex,
        "pin_length": len(pin1),
        "session_secret": session_secret,
    }
    PIN_JSON.parent.mkdir(parents=True, exist_ok=True)
    PIN_JSON.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.chmod(PIN_JSON, 0o600)
    if PIN_REF.exists():
        PIN_REF.unlink()

    subprocess.run(["sudo", "-n", "systemctl", "restart", "cavalier-mfd.service"], check=True)
    print(f"Updated Cavalier MFD PIN ({len(pin1)} digits) and restarted cavalier-mfd.service.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
