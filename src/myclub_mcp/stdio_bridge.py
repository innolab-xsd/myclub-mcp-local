"""Stdio-to-Streamable-HTTP bridge that auto-starts the local myclub-mcp server on demand."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import mcp.types as types
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from .local import default_state_dir


def _package_stamp() -> str:
    root = Path(__file__).resolve().parent
    h = hashlib.sha256()
    for rel in ('app.py', 'service.py', 'adapters.py', 'auth.py', 'errors.py', 'runtime.py', 'sessions.py', 'local.py', 'static/confirm.html'):
        f = root / rel
        if f.exists():
            h.update(f.read_bytes())
    return h.hexdigest()[:16]


def _has_inflight_operations(state_dir: Path) -> bool:
    db_path = state_dir / 'myclub.sqlite'
    if not db_path.exists():
        return False
    try:
        conn = sqlite3.connect(db_path)
        row = conn.execute("SELECT 1 FROM operations WHERE status IN ('executing','queued') LIMIT 1").fetchone()
        conn.close()
        return row is not None
    except Exception:
        return True


def ensure_server(
    url: str,
    state_dir: Path,
    *,
    enable_writes: bool = True,
    auto_restart: bool = True,
    timeout: float = 15.0,
) -> None:
    """Start the single-worker local HTTP server in the background if it is not already listening."""
    state_dir = state_dir.expanduser().resolve()
    base = url.rstrip('/')
    if base.endswith('/mcp'):
        base = base[:-4]
    health_url = f'{base}/health'
    current_stamp = _package_stamp()
    try:
        resp = httpx.get(health_url, timeout=1.0)
        if resp.status_code == 200:
            remote_stamp = resp.json().get('stamp')
            pid_file = state_dir / 'server.pid'
            if (
                not auto_restart
                or remote_stamp == current_stamp
                or not pid_file.exists()
                or _has_inflight_operations(state_dir)
            ):
                return
            try:
                os.kill(int(pid_file.read_text().strip()), signal.SIGTERM)
            except OSError:
                return
            stop_deadline = time.monotonic() + 4.0
            while time.monotonic() < stop_deadline:
                try:
                    httpx.get(health_url, timeout=0.5)
                    time.sleep(0.2)
                except Exception:
                    break
    except Exception:
        pass

    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    port = urlsplit(url).port or 8765
    cmd = [sys.executable, '-m', 'myclub_mcp.local', '--port', str(port), '--state-dir', str(state_dir), '--no-open']
    if enable_writes:
        cmd.append('--enable-writes')
    log_path = state_dir / 'server.log'
    with open(log_path, 'a', encoding='utf-8') as log:
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(health_url, timeout=1.0).status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.25)
    raise RuntimeError(f'Timed out waiting for local myclub-mcp at {health_url}. Check {log_path}.')


async def run_bridge(url: str, state_dir: Path, *, autostart: bool = True, auto_restart: bool = True, enable_writes: bool = True) -> None:
    resolved = state_dir.expanduser().resolve()
    if autostart:
        await asyncio.to_thread(ensure_server, url, resolved, enable_writes=enable_writes, auto_restart=auto_restart)
    secrets_path = resolved / 'secrets.json'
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
    parser.add_argument('--no-autostart', action='store_true', help='Do not spawn the background local server if offline.')
    parser.add_argument('--no-auto-restart', action='store_true', help='Do not restart a running server when its code stamp differs.')
    parser.add_argument('--read-only', action='store_true', help='If auto-starting, start without --enable-writes.')
    args = parser.parse_args(argv)
    try:
        auto_restart = not args.no_auto_restart and os.environ.get('MYCLUB_NO_AUTO_RESTART', '').lower() not in ('1', 'true')
        asyncio.run(run_bridge(args.url, args.state_dir, autostart=not args.no_autostart, auto_restart=auto_restart, enable_writes=not args.read_only))
    except BaseException as exc:
        text = repr(exc)
        if 'ConnectError' in text or 'Connection refused' in text or 'Errno 61' in text:
            print(f'Cannot reach local myclub-mcp at {args.url}. Start it first with ./scripts/start-local.sh --enable-writes.', file=sys.stderr)
            return 1
        raise
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
