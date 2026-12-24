"""CLI entrypoint for Cavalier Console (`python3 -m cavalier.console`)."""

from __future__ import annotations

from ..core.config import CavalierConfig
from .server import ConsoleApp, create_server


def main() -> None:
    cfg = CavalierConfig.from_env()
    app = ConsoleApp(cfg)
    srv = create_server(app)
    print(f"[cavalier-console] listening on http://{cfg.mfd_host}:{cfg.mfd_port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
