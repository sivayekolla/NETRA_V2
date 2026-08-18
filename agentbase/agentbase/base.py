"""Agent scaffolding.

Each agent is a small autonomous loop with one job. The shape is deliberately
constrained:

    observe()  -> gather facts from the API and the database
    decide()   -> turn facts into findings, and findings into actions
    act()      -> execute the actions

Two rules keep this safe to leave running unattended:

  1. Every action an agent can take is enumerated in ALLOWED_ACTIONS on that
     agent. The LLM never gets to invent an action — it can only rank, explain
     and prioritise the ones already permitted.
  2. Anything that touches life-safety (unlocking gates, clearing emergency
     lighting, closing incidents) is not in any agent's action set. Those stay
     with a human operator.

Every run is written to agent_runs so there is an audit trail of what the
automation did and why.
"""

from __future__ import annotations

import asyncio
import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from agentbase.router import router

log = logging.getLogger(__name__)


@dataclass
class Finding:
    severity: str          # info | warn | error
    summary: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class Action:
    kind: str
    target: str
    detail: dict[str, Any] = field(default_factory=dict)
    performed: bool = False
    error: str | None = None


class Agent(ABC):
    name: str = "agent"
    interval_seconds: int = 60

    #: Action kinds this agent is permitted to take. Anything else is refused
    #: even if some upstream component asks for it.
    ALLOWED_ACTIONS: frozenset[str] = frozenset()

    def __init__(self, api, session_factory) -> None:
        self.api = api
        self.session_factory = session_factory

    @abstractmethod
    async def observe(self) -> dict[str, Any]:
        """Collect the facts this agent reasons over."""

    @abstractmethod
    async def decide(self, facts: dict[str, Any]) -> tuple[list[Finding], list[Action]]:
        """Turn facts into findings and a proposed action list."""

    async def act(self, action: Action) -> None:
        """Execute one action. Override in agents that take actions."""
        raise NotImplementedError(f"{self.name} cannot perform '{action.kind}'")

    # ── Runner ─────────────────────────────────────────────────

    async def run_once(self) -> None:
        started = time.time()
        tokens_before = router.tokens_used

        findings: list[Finding] = []
        actions: list[Action] = []
        error: str | None = None

        try:
            facts = await self.observe()
            findings, actions = await self.decide(facts)

            for action in actions:
                if action.kind not in self.ALLOWED_ACTIONS:
                    action.error = f"action '{action.kind}' not permitted"
                    log.error("%s refused disallowed action %s", self.name, action.kind)
                    continue
                try:
                    await self.act(action)
                    action.performed = True
                    log.info("%s performed %s on %s", self.name, action.kind, action.target)
                except Exception as exc:
                    action.error = str(exc)
                    log.exception("%s failed action %s", self.name, action.kind)

        except Exception as exc:
            error = str(exc)
            log.exception("%s run failed", self.name)

        await self._record(
            findings, actions, error,
            tokens=router.tokens_used - tokens_before,
            duration=time.time() - started,
        )

    async def _record(
        self,
        findings: list[Finding],
        actions: list[Action],
        error: str | None,
        *,
        tokens: int,
        duration: float,
    ) -> None:
        if error:
            status = "error"
        elif any(f.severity == "error" for f in findings):
            status = "error"
        elif any(f.severity == "warn" for f in findings):
            status = "warn"
        else:
            status = "ok"

        async with self.session_factory() as db:
            await db.execute(
                text(
                    """
                    INSERT INTO agent_runs
                        (agent, started_at, finished_at, status,
                         findings, actions, tokens_used, error)
                    VALUES
                        (:agent, now() - make_interval(secs => :duration), now(),
                         :status, CAST(:findings AS jsonb), CAST(:actions AS jsonb),
                         :tokens, :error)
                    """
                ),
                {
                    "agent": self.name,
                    "duration": duration,
                    "status": status,
                    "findings": _json([f.__dict__ for f in findings]),
                    "actions": _json([a.__dict__ for a in actions]),
                    "tokens": tokens,
                    "error": error,
                },
            )
            await db.commit()

    async def run_forever(self, stop: asyncio.Event) -> None:
        # Stagger the first run so a dozen agents don't all hammer the API
        # in the same second on startup.
        await asyncio.sleep(hash(self.name) % 10)

        while not stop.is_set():
            await self.run_once()
            try:
                await asyncio.wait_for(stop.wait(), timeout=self.interval_seconds)
            except asyncio.TimeoutError:
                pass


def _json(value: Any) -> str:
    import orjson

    return orjson.dumps(value).decode()


async def summarise(prompt: str, system: str, capability: str = "fast") -> str | None:
    """Convenience wrapper so agents don't import the router directly."""
    return await router.ask(prompt, capability=capability, system=system)
