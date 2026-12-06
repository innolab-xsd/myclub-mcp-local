"""Local validation launcher. No OAuth server is simulated here."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

from cryptography.fernet import Fernet


def load_secrets(state_dir: Path) -> dict[str,str]:
    state_dir.mkdir(parents=True,exist_ok=True,mode=0o700)
    if state_dir.is_symlink(): raise ValueError('State directory cannot be a symlink.')
    os.chmod(state_dir,0o700)
    path=state_dir/'secrets.json'
    if path.is_symlink(): raise ValueError('Secrets file cannot be a symlink.')
    try:
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    except FileExistsError:
        os.chmod(path,0o600)
        data=json.loads(path.read_text())
    else:
        data={'encryption_key':Fernet.generate_key().decode(),'session_secret':secrets.token_urlsafe(48),'mcp_token':secrets.token_urlsafe(48)}
        with os.fdopen(fd,'w') as stream: json.dump(data,stream)
    if set(data)!= {'encryption_key','session_secret','mcp_token'} or any(not isinstance(v,str) or len(v)<32 for v in data.values()):
        raise ValueError('Local secrets are invalid. Restore the original file; do not regenerate it over existing browser state.')
    Fernet(data['encryption_key'].encode())
    return data


def default_state_dir():
    if sys.platform=='darwin': return Path.home()/'Library'/'Application Support'/'myclub-mcp'
    return Path.home()/'.local'/'share'/'myclub-mcp'


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding='utf-8').strip()
    return json.loads(text) if text else {}


def install_antigravity(state_dir: Path, port: int = 8765, plugin_dir: Path | None = None, legacy_config_path: Path | None = None) -> Path:
    target_dir = plugin_dir or (Path.home() / '.gemini' / 'config' / 'plugins' / 'myclub')
    target_dir.mkdir(parents=True, exist_ok=True)
    args = ['-m', 'myclub_mcp.stdio_bridge']
    if port != 8765:
        args += ['--url', f'http://127.0.0.1:{port}/mcp']
    if state_dir != default_state_dir():
        args += ['--state-dir', str(state_dir)]
    (target_dir / 'plugin.json').write_text(
        json.dumps({'name': 'myclub', 'description': 'PPJ myClub training attendance with in-chat confirmation cards.'}, indent=2) + '\n',
        encoding='utf-8',
    )
    mcp_cfg = target_dir / 'mcp_config.json'
    mcp_cfg.write_text(
        json.dumps({'mcpServers': {'local': {'command': sys.executable, 'args': args}}}, indent=2) + '\n',
        encoding='utf-8',
    )
    legacy = legacy_config_path if legacy_config_path is not None else (Path.home() / '.gemini' / 'config' / 'mcp_config.json')
    if plugin_dir is None and legacy.exists():
        legacy_data = _load_json(legacy)
        if isinstance(legacy_data.get('mcpServers'), dict) and 'myclub-local' in legacy_data['mcpServers']:
            legacy_data['mcpServers'].pop('myclub-local', None)
            legacy.write_text(json.dumps(legacy_data, indent=2) + '\n', encoding='utf-8')
    return target_dir


def install_opencode(state_dir: Path | None = None, port: int = 8765, config_path: Path | None = None) -> Path:
    target = config_path or (Path.home() / '.config' / 'opencode' / 'opencode.json')
    target.parent.mkdir(parents=True, exist_ok=True)
    data = _load_json(target)
    mcp = data.setdefault('mcp', {})
    servers = mcp.setdefault('servers', {})
    cmd = [sys.executable, '-m', 'myclub_mcp.stdio_bridge']
    if port != 8765:
        cmd += ['--url', f'http://127.0.0.1:{port}/mcp']
    if state_dir is not None and state_dir != default_state_dir():
        cmd += ['--state-dir', str(state_dir)]
    servers['myclub-local'] = {
        'type': 'local',
        'command': cmd,
    }
    target.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
    return target


def install_cursor(state_dir: Path | None = None, port: int = 8765, config_path: Path | None = None) -> Path:
    target = config_path or (Path.home() / '.cursor' / 'mcp.json')
    target.parent.mkdir(parents=True, exist_ok=True)
    data = _load_json(target)
    servers = data.setdefault('mcpServers', {})
    args = ['-m', 'myclub_mcp.stdio_bridge']
    if port != 8765:
        args += ['--url', f'http://127.0.0.1:{port}/mcp']
    if state_dir is not None and state_dir != default_state_dir():
        args += ['--state-dir', str(state_dir)]
    servers['myclub-local'] = {'command': sys.executable, 'args': args}
    target.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
    return target


def install_claude(state_dir: Path | None = None, port: int = 8765, config_path: Path | None = None) -> Path:
    if config_path is not None:
        target = config_path
    elif sys.platform == 'darwin':
        target = Path.home() / 'Library' / 'Application Support' / 'Claude' / 'claude_desktop_config.json'
    else:
        target = Path.home() / '.config' / 'Claude' / 'claude_desktop_config.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    data = _load_json(target)
    servers = data.setdefault('mcpServers', {})
    args = ['-m', 'myclub_mcp.stdio_bridge']
    if port != 8765:
        args += ['--url', f'http://127.0.0.1:{port}/mcp']
    if state_dir is not None and state_dir != default_state_dir():
        args += ['--state-dir', str(state_dir)]
    servers['myclub-local'] = {'command': sys.executable, 'args': args}
    target.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
    return target


_SHORTHANDS = {
    'agy': ['--setup-antigravity'],
    'antigravity': ['--setup-antigravity'],
    'claude': ['--setup-claude'],
    'cursor': ['--setup-cursor'],
    'opencode': ['--setup-opencode'],
    'connect': ['--enable-writes'],
}


def main(argv=None):
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] in _SHORTHANDS:
        raw_argv = _SHORTHANDS[raw_argv[0]] + raw_argv[1:]
    parser=argparse.ArgumentParser(
        description='Run the real myClub adapter locally with loopback-only access.',
        epilog='Shorthands: agy | claude | cursor | opencode (client setup), connect (start with writes enabled).',
    )
    parser.add_argument('--state-dir',type=Path,default=default_state_dir())
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--enable-writes',action='store_true',help='Explicitly enable real myClub attendance changes; human browser confirmation is still required.')
    parser.add_argument('--auto-confirm',action='store_true',help='Local dev only: let the MCP tool prepare and confirm immediately. Requires --enable-writes.')
    parser.add_argument('--opencode',action='store_true',help='Launch installed OpenCode with the saved MCP bearer token in its environment; server must already be running.')
    parser.add_argument('--setup-antigravity',action='store_true',help='Register myclub-local in ~/.gemini/config/plugins/myclub and exit.')
    parser.add_argument('--setup-claude',action='store_true',help='Register myclub-local in Claude Desktop config and exit.')
    parser.add_argument('--setup-opencode',action='store_true',help='Register myclub-local in ~/.config/opencode/opencode.json and exit.')
    parser.add_argument('--setup-cursor',action='store_true',help='Register myclub-local in ~/.cursor/mcp.json and exit.')
    parser.add_argument('--no-open',action='store_true',help='Do not auto-open the one-time portal link on first run.')
    args=parser.parse_args(raw_argv)
    if not 1024<=args.port<=65535: parser.error('--port must be 1024–65535')
    if args.auto_confirm and not args.enable_writes: parser.error('--auto-confirm requires --enable-writes')
    state=args.state_dir.expanduser().resolve()
    if args.setup_antigravity:
        path=install_antigravity(state,args.port)
        print(f'Installed Antigravity plugin in {path}',flush=True)
        return 0
    if args.setup_claude:
        path=install_claude(state,args.port)
        print(f'Configured Claude Desktop MCP in {path}',flush=True)
        return 0
    if args.setup_opencode:
        path=install_opencode(state,args.port)
        print(f'Configured OpenCode MCP in {path}',flush=True)
        return 0
    if args.setup_cursor:
        path=install_cursor(state,args.port)
        print(f'Configured Cursor MCP in {path}',flush=True)
        return 0
    creds=load_secrets(state)
    env=os.environ.copy()
    if args.opencode:
        # Pass only the tool credential, never the browser-state key or portal secret.
        for name in ('STATE_ENCRYPTION_KEY','SESSION_SECRET','OIDC_WEB_CLIENT_SECRET','DEMO_TOKEN'):
            env.pop(name,None)
        env['MYCLUB_MCP_TOKEN']=creds['mcp_token']
        try: return subprocess.call(['opencode'],env=env)
        except FileNotFoundError: parser.error('opencode was not found in PATH')
    env.update({'APP_MODE':'local','PUBLIC_URL':f'http://127.0.0.1:{args.port}',
        'DB_PATH':str(state/'myclub.sqlite'),'STATE_ENCRYPTION_KEY':creds['encryption_key'],
        'SESSION_SECRET':creds['session_secret'],'MYCLUB_MCP_TOKEN':creds['mcp_token'],
        'LIVE_WRITES_ENABLED':'true' if args.enable_writes else 'false','LOCAL_HEADED_LOGIN':'true',
        'LOCAL_AUTO_CONFIRM':'true' if args.auto_confirm else 'false',
        'LOCAL_AUTO_OPEN':'false' if args.no_open else 'true'})
    os.environ.update(env)
    print('Local real-myClub validation; writes '+('ENABLED (browser confirmation required).' if args.enable_writes else 'DISABLED.'),flush=True)
    if args.auto_confirm: print('AUTO-CONFIRM ENABLED: MCP may change attendance without a second human click. Local dev only.',flush=True)
    print('State directory: '+str(state)+'; preserve secrets.json to keep saved sessions readable.',flush=True)
    browser_marker=state/'.chromium-ready'
    if not os.environ.get('CHROMIUM_EXECUTABLE_PATH') and not browser_marker.exists():
        print('Checking Playwright Chromium browser...',flush=True)
        subprocess.check_call([sys.executable,'-m','playwright','install','chromium'])
        browser_marker.touch()
    from .app import main as run
    run()


if __name__=='__main__': raise SystemExit(main())
