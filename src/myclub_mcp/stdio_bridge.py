"""Stdio-to-Streamable-HTTP bridge for local MCP clients that do not pass Bearer headers."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

import httpx
import mcp.types as types
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from .local import default_state_dir


async def run_bridge(url: str, state_dir: Path) -> None:
    secrets_path = state_dir.expanduser().resolve() / 'secrets.json'
    token = json.loads(secrets_path.read_text())['mcp_token']
    headers = {'Authorization': f'Bearer {token}'}

    async with httpx.AsyncClient(headers=headers, timeout=120.0) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as client:
                init = await client.initialize()
                server = Server(init.serverInfo.name, instructions=init.instructions)

                async def list_tools(_req: types.ListToolsRequest) -> types.ServerResult:
                    return types.ServerResult(await client.list_tools())

                async def call_tool(req: types.CallToolRequest) -> types.ServerResult:
                    res = await client.call_tool(req.params.name, req.params.arguments or {})
                    return types.ServerResult(res)

                async def list_resources(_req: types.ListResourcesRequest) -> types.ServerResult:
                    return types.ServerResult(await client.list_resources())

                async def read_resource(req: types.ReadResourceRequest) -> types.ServerResult:
                    res = await client.read_resource(req.params.uri)
                    return types.ServerResult(res)

                server.request_handlers[types.ListToolsRequest] = list_tools
                server.request_handlers[types.CallToolRequest] = call_tool
                server.request_handlers[types.ListResourcesRequest] = list_resources
                server.request_handlers[types.ReadResourceRequest] = read_resource

                opts = server.create_initialization_options()
                async with stdio_server() as (s_read, s_write):
                    await server.run(s_read, s_write, opts)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Bridge stdio MCP to local myclub-mcp HTTP endpoint.')
    parser.add_argument('--url', default='http://127.0.0.1:8765/mcp')
    parser.add_argument('--state-dir', type=Path, default=default_state_dir())
    args = parser.parse_args(argv)
    try:
        asyncio.run(run_bridge(args.url, args.state_dir))
    except BaseException as exc:
        text = repr(exc)
        if 'ConnectError' in text or 'Connection refused' in text or 'Errno 61' in text:
            print(f'Cannot reach local myclub-mcp at {args.url}. Start it first with ./scripts/start-local.sh --enable-writes.', file=sys.stderr)
            return 1
        raise
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
