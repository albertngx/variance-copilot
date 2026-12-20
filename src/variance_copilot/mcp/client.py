"""The orchestrator's in-process MCP client, bound to one run's tool session (ADR-009)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from mcp import Client, types
from mcp.client.client import ConnectMode

from variance_copilot import __version__
from variance_copilot.mcp.server import build_server
from variance_copilot.tools.session import ToolSession

ORCHESTRATOR = types.Implementation(name="variance-copilot-orchestrator", version=__version__)


@asynccontextmanager
async def open_tool_client(
    session: ToolSession, *, mode: ConnectMode = "auto"
) -> AsyncIterator[Client]:
    """A connected client whose every tool call runs in ``session``."""
    server = build_server(session.registry, lambda _ctx: session)
    async with Client(server, mode=mode, client_info=ORCHESTRATOR) as client:
        yield client
