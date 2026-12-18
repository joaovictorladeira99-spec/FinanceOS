"""Adaptador HTTP para Vercel Python Functions (Neon PostgreSQL)."""
import os
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["FINANCEOS_VERCEL"] = "1"
os.environ["FINANCEOS_DATA_DIR"] = "/tmp/financeos_neon_fallback"

from app import create_app

app = create_app()


class handler(BaseHTTPRequestHandler):
    def _handle(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0 or length > app.config["MAX_CONTENT_LENGTH"]:
                self.send_error(413)
                return
            body = self.rfile.read(length) if length else b""
            response = app.dispatch(self.command, self.path, dict(self.headers), body)
            self.send_response(response.status_code)
            for k, v in response.headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(response.data)))
            self.end_headers()
            self.wfile.write(response.data)
        except (BrokenPipeError, ConnectionResetError):
            return

    do_GET = do_POST = do_PUT = do_DELETE = _handle
