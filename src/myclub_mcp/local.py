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


def main(argv=None):
    parser=argparse.ArgumentParser(description='Run the real myClub adapter locally with loopback-only access.')
    parser.add_argument('--state-dir',type=Path,default=default_state_dir())
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--enable-writes',action='store_true',help='Explicitly enable real myClub attendance changes; human browser confirmation is still required.')
    parser.add_argument('--auto-confirm',action='store_true',help='Local dev only: let the MCP tool prepare and confirm immediately. Requires --enable-writes.')
    parser.add_argument('--opencode',action='store_true',help='Launch installed OpenCode with the saved MCP bearer token in its environment; server must already be running.')
    args=parser.parse_args(argv)
    if not 1024<=args.port<=65535: parser.error('--port must be 1024–65535')
    if args.auto_confirm and not args.enable_writes: parser.error('--auto-confirm requires --enable-writes')
    state=args.state_dir.expanduser().resolve()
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
        'LOCAL_AUTO_CONFIRM':'true' if args.auto_confirm else 'false'})
    os.environ.update(env)
    print('Local real-myClub validation; writes '+('ENABLED (browser confirmation required).' if args.enable_writes else 'DISABLED.'),flush=True)
    if args.auto_confirm: print('AUTO-CONFIRM ENABLED: MCP may change attendance without a second human click. Local dev only.',flush=True)
    print('State directory: '+str(state)+'; preserve secrets.json to keep saved sessions readable.',flush=True)
    from .app import main as run
    run()


if __name__=='__main__': raise SystemExit(main())
