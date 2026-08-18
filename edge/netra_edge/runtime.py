"""Event-loop setup shared by the edge node and the simulator.

Exists for one reason: on Windows, `asyncio.run()` alone is not enough to run
anything that talks MQTT.

aiomqtt wraps paho-mqtt, and paho hands its socket to the running loop with
`loop.add_reader()` / `loop.add_writer()`. Windows has defaulted to
`ProactorEventLoop` since Python 3.8, and Proactor does not implement either
call — it raises `NotImplementedError` from inside a callback, so the failure
surfaces as two tracebacks that name `AbstractEventLoop.add_reader` and say
nothing about MQTT, followed by the connect attempt dying. It is a confusing
way to lose an afternoon, and it makes every documented Windows workflow in
`docs/14_Local_Test_Environment.md` fail at the first broker connection.

`SelectorEventLoop` implements both. Its documented limitations on Windows —
a 512-socket ceiling and no subprocess support — do not apply here: an edge
node holds one broker connection, a handful of cameras and no child
processes.

Nothing changes on Linux, which is where this actually deploys.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any, Coroutine


def run_async(coro: Coroutine[Any, Any, Any]) -> Any:
    """`asyncio.run()`, on a loop that can host an MQTT client on any OS."""
    if sys.platform != "win32":
        return asyncio.run(coro)

    # 3.12 added loop_factory, which is the supported way to choose a loop.
    # set_event_loop_policy still works but is deprecated from 3.14 and is
    # scheduled for removal, so prefer the factory wherever it exists.
    if sys.version_info >= (3, 12):
        return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)

    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    return asyncio.run(coro)
