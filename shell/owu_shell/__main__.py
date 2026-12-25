"""Start the OwuMobile thin shell: ``python -m owu_shell``."""

from __future__ import annotations

import logging

from aiohttp import web

from .app import create_app
from .config import Config


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    cfg = Config.from_env()
    app = create_app(cfg)
    logging.getLogger(__name__).info(
        "OwuMobile shell listening on http://%s:%d -> %s",
        cfg.listen_host,
        cfg.listen_port,
        cfg.upstream,
    )
    web.run_app(app, host=cfg.listen_host, port=cfg.listen_port, access_log=None)


if __name__ == "__main__":
    main()