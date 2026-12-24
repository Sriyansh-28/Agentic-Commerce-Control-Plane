"""AgentGuard over MCP, so an AI agent can buy things within its limits.

    AGENTGUARD_URL=https://your-app.vercel.app/api
    AGENTGUARD_API_KEY=<a key with the agent role only>
    python agentguard_mcp.py

This file only forwards calls to the AgentGuard API. Every rule lives there, so
nothing an agent says to this server can loosen a limit.
"""

import os
import sys
from typing import Annotated, Any
from urllib.parse import quote, urlsplit

import httpx2
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

INSTRUCTIONS = """\
Buy things within a spending authority that a person gave you.

1. propose_purchase asks for a decision. Nothing is paid.
2. execute_purchase creates the payment order, after checking everything again.
3. A person completes the payment. You cannot.

BLOCKED is a final decision, not an error to work around. Tell the user the reasons.
"""

AuthorityId = Annotated[str, Field(description="The authority the user gave you.")]
TransactionId = Annotated[str, Field(description="From propose_purchase.")]


def build_server(http: httpx2.AsyncClient) -> MCPServer:
    server = MCPServer("AgentGuard", instructions=INSTRUCTIONS, log_level="WARNING")
    key_checked = False

    async def send(method: str, path: str, body: dict | None, if_lost: str) -> dict:
        try:
            reply = await http.request(method, path, json=body)
        except httpx2.HTTPError as exc:
            raise ToolError(
                f"No answer from AgentGuard ({type(exc).__name__}). {if_lost}"
            ) from exc
        try:
            data = reply.json()
        except ValueError:
            data = {}
        if reply.is_success and isinstance(data, dict):
            return data
        detail = data.get("detail") if isinstance(data, dict) else None
        raise ToolError(f"AgentGuard answered {reply.status_code}: {detail}")

    async def call(
        method: str, path: str, body: dict | None = None, if_lost: str = "Try again."
    ) -> dict:
        nonlocal key_checked
        if not key_checked:
            me = await send("GET", "/me", None, "Try again.")
            if me.get("roles") != ["agent"]:
                raise ToolError(
                    "This server needs an API key with the agent role only. "
                    "Ask the user to change AGENTGUARD_API_KEY."
                )
            key_checked = True
        return await send(method, path, body, if_lost)

    @server.tool(annotations=ToolAnnotations(destructive_hint=False))
    async def propose_purchase(
        request: Annotated[
            str,
            Field(
                description="What to buy, in words, with a budget. "
                "Example: Buy size-9 running shoes under ₹4,000"
            ),
        ],
        authority_id: AuthorityId,
        product_ids: Annotated[
            list[str], Field(description="Products to choose from.")
        ],
    ) -> dict[str, Any]:
        """Ask whether a purchase is allowed. No money moves.

        AgentGuard picks the product and takes the price from the merchant.
        """
        return await call(
            "POST",
            "/agent/purchase",
            {
                "request": request,
                "authority_id": authority_id,
                "product_ids": product_ids,
            },
            if_lost="It is safe to propose again. A proposal holds no budget.",
        )

    @server.tool(
        annotations=ToolAnnotations(destructive_hint=True, idempotent_hint=True)
    )
    async def execute_purchase(transaction_id: TransactionId) -> dict[str, Any]:
        """Create the payment order for an AUTHORIZED proposal. Holds the budget.

        Safe to repeat with the same transaction_id: it never creates a second order.
        """
        return await call(
            "POST",
            "/transactions/execute",
            {"transaction_id": transaction_id},
            if_lost="It may have gone through. Call this again with the same "
            "transaction_id. Do not make a new proposal.",
        )

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def get_transaction(transaction_id: TransactionId) -> dict[str, Any]:
        """Read the current state of a purchase."""
        return await call("GET", f"/transactions/{quote(transaction_id, safe='')}")

    @server.tool(annotations=ToolAnnotations(read_only_hint=True))
    async def read_audit(authority_id: AuthorityId) -> dict[str, Any]:
        """Read everything recorded under an authority, and whether it is intact."""
        return await call("GET", f"/audit/authorities/{quote(authority_id, safe='')}")

    return server


def check_url(url: str) -> None:
    parts = urlsplit(url)
    local = parts.hostname in {"localhost", "127.0.0.1", "::1"}
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        sys.exit("AGENTGUARD_URL must use https, or the API key could be read.")


def main() -> None:
    url = os.environ.get("AGENTGUARD_URL", "")
    key = os.environ.get("AGENTGUARD_API_KEY", "")
    if not url or not key:
        sys.exit("Set AGENTGUARD_URL and AGENTGUARD_API_KEY.")
    check_url(url)
    http = httpx2.AsyncClient(
        base_url=url, headers={"Authorization": f"Bearer {key}"}, timeout=30
    )
    build_server(http).run()


if __name__ == "__main__":
    main()
