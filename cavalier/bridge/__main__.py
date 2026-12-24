"""CLI entrypoint for Cavalier Bridge (`python3 -m cavalier.bridge`)."""

from __future__ import annotations

from ..core.config import CavalierConfig
from .server import BridgeApp, create_server


def main() -> None:
    cfg = CavalierConfig.from_env()
    app = BridgeApp(cfg)
    srv = create_server(app)
    print(f"[cavalier-bridge] listening on http://{cfg.bridge_host}:{cfg.bridge_port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.driver.stop()
        srv.server_close()


if __name__ == "__main__":
    main()
