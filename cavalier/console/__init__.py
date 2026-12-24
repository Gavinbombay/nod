"""Cavalier Console package (modular HttpRouter server + SQLite storage)."""

from .db import CavalierDB
from .server import ConsoleApp, create_server

__all__ = ["CavalierDB", "ConsoleApp", "create_server"]
