"""Agent base entry point — the 24/7 maintenance loop.

Runs every agent concurrently, each on its own cadence. Designed to be left
running: it authenticates lazily, survives the backend restarting under it,
and never exits on a transient failure.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agentbase.agents import ALL_AGENTS
from agentbase.router import router

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
)
log = logging.getLogger("agentbase")

API_BASE = os.getenv("AGENT_API_URL", "http://backend:8000")
API_EMAIL = os.getenv("BOOTSTRAP_ADMIN_EMAIL", "admin@netra.local")
API_PASSWORD = os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "")

# asyncpg needs the plain postgres scheme; the backend's URL carries the
# SQLAlchemy dialect prefix, so normalise whichever we're handed.
DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+asyncpg://netra:netra@postgres:5432/netra"
).replace("postgresql://", "postgresql+asyncpg://")


class ApiClient:
    """Thin authenticated wrapper around the command-tier API."""

    def __init__(self) -> None:
        self._client = httpx.AsyncClient(
            base_url=f"{API_BASE}/api/v1", timeout=15.0
        )
        self._token: str | None = None

    async def close(self) -> None:
        await self._client.aclose()

    async def _auth(self) -> str:
        if self._token:
            return self._token

        response = await self._client.post(
            "/auth/login", json={"email": API_EMAIL, "password": API_PASSWORD}
        )
        response.raise_for_status()
        self._token = response.json()["access_token"]
        return self._token

    async def _request(self, method: str, path: str, json=None):
        token = await self._auth()
        response = await self._client.request(
            method, path, json=json, headers={"Authorization": f"Bearer {token}"}
        )

        if response.status_code == 401:
            # Token expired mid-flight. Re-auth once; a second failure is real.
            self._token = None
            token = await self._auth()
            response = await self._client.request(
                method, path, json=json,
                headers={"Authorization": f"Bearer {token}"},
            )

        response.raise_for_status()
        return response.json() if response.content else None

    async def get(self, path: str):
        return await self._request("GET", path)

    async def post(self, path: str, json=None):
        return await self._request("POST", path, json)


async def wait_for_backend(api: ApiClient, stop: asyncio.Event) -> bool:
    """Block until the backend answers, so agents don't spin on startup."""
    delay = 2
    while not stop.is_set():
        try:
            await api.get("/health")
            log.info("backend reachable")
            return True
        except Exception as exc:
            log.info("waiting for backend (%s), retry in %ss", exc, delay)
            try:
                await asyncio.wait_for(stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
            delay = min(delay * 2, 30)
    return False


async def main() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_: stop.set())

    engine = create_async_engine(DATABASE_URL, pool_size=5, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    api = ApiClient()

    if not await wait_for_backend(api, stop):
        await api.close()
        return

    if not router.enabled:
        log.warning(
            "OMNIROUT_API_KEY not set — agents run on deterministic rules "
            "only; narrative summaries will be skipped"
        )

    agents = [cls(api, session_factory) for cls in ALL_AGENTS]
    log.info(
        "agent base up with %s agents: %s",
        len(agents), ", ".join(a.name for a in agents),
    )

    tasks = [
        asyncio.create_task(agent.run_forever(stop), name=agent.name)
        for agent in agents
    ]

    await stop.wait()
    log.info("shutting down")

    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)

    await api.close()
    await router.close()
    await engine.dispose()
    log.info("stopped")


if __name__ == "__main__":
    asyncio.run(main())
