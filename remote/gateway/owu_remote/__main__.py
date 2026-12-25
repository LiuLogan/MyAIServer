"""Entry point: ``python -m owu_remote`` starts the gateway."""

from __future__ import annotations

import asyncio
import logging
import os

from aiohttp import web

from .app import create_app
from .config import Config
from .store import Store


def main() -> None:
    cfg = Config.from_env(dict(os.environ))
    level = getattr(logging, cfg.log_level, logging.INFO)
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    store = Store(cfg.state_dir)
    app = create_app(cfg, store)

    async def _run() -> None:
        # Access lines include paths, queries and referrers. Do not persist them.
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, cfg.listen_host, cfg.listen_port)
        await site.start()
        logging.info("owu-remote gateway listening on %s:%d", cfg.listen_host, cfg.listen_port)
        try:
            await asyncio.Event().wait()
        finally:
            await runner.cleanup()

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
