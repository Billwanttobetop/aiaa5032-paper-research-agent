"""Start the local app, wait for readiness, and open its browser page."""
import argparse
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

APP = 'aiaa5032-paper-research-agent'
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def project_paths():
    here = Path(__file__).resolve().parents[1]
    root = here.parent if here.name == 'team' and (here.parent / 'run.py').is_file() else here
    app = root / 'team' if (root / 'team/ui').is_dir() else root
    return root, app


def interpreter(root, app):
    for folder in (root / '.venv', app / '.venv'):
        candidate = folder / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def status(url):
    try:
        with OPENER.open(url + '/api/health', timeout=0.5) as response:
            return json.load(response)
    except (OSError, ValueError):
        return {}


def stop(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Start Paper Research and open the browser.')
    parser.add_argument('--port', type=int, default=8770)
    parser.add_argument('--no-browser', action='store_true', help='Keep the browser closed (automated checks).')
    parser.add_argument('--check', action='store_true', help='Check the environment without starting a server.')
    parser.add_argument('--ready-timeout', type=float, default=45)
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535 or not 0 < args.ready_timeout <= 300:
        parser.error('Use a port from 1 to 65535 and a timeout from 0 to 300 seconds.')
    root, app = project_paths()
    url = 'http://127.0.0.1:' + str(args.port)
    identity = hashlib.sha256(str(app.resolve()).encode()).hexdigest()[:12]
    if not args.check:
        current = status(url)
        if current.get('application') == APP and current.get('instance') == identity:
            print('Paper Research is already running: ' + url, flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        with socket.socket() as probe:
            probe.settimeout(0.5)
            if probe.connect_ex(('127.0.0.1', args.port)) == 0:
                print('Port is already in use by another service or project copy. Close that service, or use --port 8771.', flush=True)
                return 1
    python = interpreter(root, app)
    try:
        check = subprocess.run([python, '-c',
        'import sys; sys.exit("Python 3.10-3.13 is required.") if not (3,10)<=sys.version_info[:2]<=(3,13) else None; import sklearn, pypdf'],
        cwd=app, capture_output=True, text=True)
    except OSError:
        print('The local Python environment cannot run. Recreate it using Setup.', flush=True)
        return 1
    if check.returncode:
        print('Environment is not ready. Run Setup.command (macOS), Setup.bat (Windows), or sh scripts/bootstrap.sh (Linux).', flush=True)
        print('If a copied .venv belongs to another computer, recreate it using Setup.', flush=True)
        return 1
    if args.check:
        print('Environment ready. Use Start.command, Start.bat, or sh start.sh.', flush=True)
        return 0
    print('Starting Paper Research: ' + url, flush=True)
    print('Keep this terminal open. Press Ctrl+C to stop the server.', flush=True)
    child = subprocess.Popen([python, '-B', '-m', 'ui.server', '--host', '127.0.0.1', '--port', str(args.port)], cwd=app)
    try:
        deadline = time.monotonic() + args.ready_timeout
        while time.monotonic() < deadline:
            if child.poll() is not None:
                print('Startup failed. Check the service message above.', flush=True)
                return child.returncode or 1
            ready = status(url)
            if ready.get('application') == APP and ready.get('instance') == identity:
                print('Ready: ' + url, flush=True)
                if not args.no_browser and not webbrowser.open(url):
                    print('Open the address above in your browser.', flush=True)
                return child.wait()
            time.sleep(0.2)
        print('Startup timed out. The server started by this launcher will stop.', flush=True)
        return 1
    except KeyboardInterrupt:
        print('\nStopping Paper Research.', flush=True)
        return 0
    finally:
        stop(child)


if __name__ == '__main__':
    raise SystemExit(main())
