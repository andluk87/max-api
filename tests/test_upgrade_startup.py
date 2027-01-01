"""Run the in-container part of the Ollama installer against a local test server."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import threading

import pytest


ADMIN = runpy.run_path(str(Path(__file__).parents[1] / 'scripts/upgrade-ollama.py'))['ADMIN']
KEY = 'fake-admin-key-for-the-startup-test'
SETTINGS = {'provider': 'ollama', 'ollama': 'http://ollama:11434', 'model': 'qwen2.5:3b'}


def read_settings(port):
    command = '\0'.join(['uvicorn', 'app.main:app', '--host', '0.0.0.0', '--port', str(port), '']).encode()
    setup = f"""from pathlib import Path
from unittest.mock import patch
patch.object(Path, 'read_bytes', return_value={command!r}).start()
"""
    result = subprocess.run([sys.executable, '-', '{"op":"read"}'], input=setup + ADMIN,
                            env=dict(os.environ, API_KEY=KEY), capture_output=True, text=True, timeout=8)
    assert KEY not in result.stdout + result.stderr
    assert 'Traceback' not in result.stderr
    return result


def test_refused_connection_is_retryable():
    with socket.socket() as reserved:
        # Keep a port reserved but not listening, as during Uvicorn startup.
        reserved.bind(('127.0.0.1', 0))
        assert read_settings(reserved.getsockname()[1]).returncode == 75


@pytest.mark.parametrize('case', ['ready', 'wrong-service', 'redirect', 'forbidden'])
def test_local_api_readiness(case):
    seen = []
    title = 'Other API' if case == 'wrong-service' else 'MAX User Account API'
    responses = {
        '/healthz': {'ok': True},
        '/openapi.json': {'info': {'title': title, 'version': '1.14.2'}, 'paths': {}},
        '/api/admin/news': {'settings': SETTINGS},
    }

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get('Authorization')))
            status = 200
            if self.path == '/api/admin/news':
                status = {'redirect': 302, 'forbidden': 403}.get(case, 200)
            self.send_response(status)
            if status == 302:
                self.send_header('Location', '/unexpected')
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            body = responses.get(self.path) if status == 200 else {'detail': KEY}
            self.wfile.write(json.dumps(body).encode())

    with HTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            result = read_settings(server.server_port)
        finally:
            server.shutdown()
            thread.join()

    expected = [('/healthz', None), ('/openapi.json', None)]
    if case != 'wrong-service':
        expected.append(('/api/admin/news', 'Bearer ' + KEY))
    assert seen == expected
    if case == 'ready':
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == SETTINGS
    else:
        assert result.returncode not in (0, 75)
