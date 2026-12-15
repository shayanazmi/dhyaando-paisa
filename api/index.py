"""Single Vercel Python Serverless entrypoint routing all `/api/*` paths."""

from __future__ import annotations

import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

for _p in Path(__file__).resolve().parents:
    if (_p / "src").is_dir():
        if str(_p / "src") not in sys.path:
            sys.path.insert(0, str(_p / "src"))
        break

from calm_signal.web_api.router import dispatch_request  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        dispatch_request(self, "GET")

    def do_POST(self) -> None:
        dispatch_request(self, "POST")

    def do_DELETE(self) -> None:
        dispatch_request(self, "DELETE")
