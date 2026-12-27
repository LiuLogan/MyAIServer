"""Entry point: ``python -m owu_remote`` starts the gateway.

Hot-upgrade readiness (so future deployments do not need to kill live
connections):
* the listener binds with ``SO_REUSEPORT`` so a second (candidate) process can
  bind the same loopback port alongside the running one;
* SIGTERM/SIGINT enter a graceful drain instead of an abrupt exit: the
  listening socket is closed immediately (no new connections) while already
  established HTTP/SSE/WebSocket connections keep running until they close or
  ``OWU_REMOTE_DRAIN_TIMEOUT`` seconds elapse.

Note: the instance deployed before this change was started without
``SO_REUSEPORT`` / drain handlers, so switching to this version itself still
needs an owner-approved restart; the handover capability applies from this
version onward.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal

from aiohttp import web

from .app import create_app
from .config import Config
from .store import Store

DEFAULT_DRAIN_TIMEOUT = 300


def _drain_timeout() -> int:
    raw = os.environ.get("OWU_REMOTE_DRAIN_TIMEOUT", "")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_DRAIN_TIMEOUT
    return value if value > 0 else DEFAULT_DRAIN_TIMEOUT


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
        site = web.TCPSite(
            runner, cfg.listen_host, cfg.listen_port, reuse_port=True
        )
        await site.start()
        logging.info("owu-remote gateway listening on %s:%d", cfg.listen_host, cfg.listen_port)

        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, stop.set)
            except (NotImplementedError, RuntimeError, ValueError):
                pass

        await stop.wait()
        timeout = _drain_timeout()
        logging.info("shutdown signal received; draining connections (timeout %ss)", timeout)
        try:
            # Closes the listening socket right away, then waits for existing
            # connections/handlers to finish.
            await asyncio.wait_for(site.stop(), timeout=timeout)
            logging.info("graceful drain complete")
        except asyncio.TimeoutError:
            logging.warning("drain timeout reached; closing remaining connections")
        except Exception:
            logging.warning("drain failed", exc_info=True)
        try:
            await asyncio.wait_for(runner.cleanup(), timeout=5)
        except Exception:
            pass

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()