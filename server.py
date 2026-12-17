#!/usr/bin/env python3
"""ReasonTrace local web server. Python 3.10+, standard library only."""
from __future__ import annotations

import argparse
import json
import mimetypes
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from evidence_lab import __version__
from evidence_lab.engine import DATA_DIR, Engine

ROOT = Path(__file__).resolve().parent
LAB = ROOT / "evidence_lab"
STATIC = LAB / "static"
ENGINE = Engine()
PARADIGMS = json.loads((DATA_DIR / "paradigms.json").read_text(encoding="utf-8"))
SELFCHECK_PATH = DATA_DIR / "selfcheck.json"

_STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
    "/favicon.ico": (None, None),
}


def _selfcheck() -> dict:
    if SELFCHECK_PATH.exists():
        return json.loads(SELFCHECK_PATH.read_text(encoding="utf-8"))
    return {"status": "not_run", "passed": 0, "total": 0, "cases": [], "generated_at": None}


class ReasonTraceHandler(BaseHTTPRequestHandler):
    server_version = "ReasonTrace/" + __version__

    def log_message(self, fmt: str, *args) -> None:  # keep the classroom console quiet
        if getattr(self, "_verbose", False):
            super().log_message(fmt, *args)

    def _headers(self, content_type: str, length: int) -> None:
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'")

    def _json(self, payload: dict, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._headers("application/json; charset=utf-8", len(raw))
        self.end_headers()
        self.wfile.write(raw)

    def _origin_is_local(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        host = self.headers.get("Host", "")
        return origin in {f"http://{host}", f"http://127.0.0.1:{self.server.server_port}", f"http://localhost:{self.server.server_port}"}

    def do_GET(self) -> None:  # noqa: N802
        route = urlsplit(self.path).path
        try:
            if route == "/api/health":
                return self._json({"status": "ok", "service": "ReasonTrace", "version": __version__, "llm_called": False})
            if route == "/api/meta":
                return self._json({
                    "brand": "思证 ReasonTrace",
                    "version": __version__,
                    "documents": len(ENGINE.docs),
                    "main_documents": sum(not d.raw["id"].endswith("_notice") and d.raw["id"] not in {"citation_style"} for d in ENGINE.docs),
                    "threshold": ENGINE.threshold,
                    "mode": "extractive-only",
                })
            if route == "/api/paradigms":
                return self._json(PARADIGMS)
            if route == "/api/samples":
                return self._json({"samples": ENGINE.data["samples"]})
            if route == "/api/selfcheck":
                return self._json(_selfcheck())
            if route in _STATIC_FILES:
                filename, content_type = _STATIC_FILES[route]
                if filename is None:
                    self.send_response(HTTPStatus.NO_CONTENT)
                    self.end_headers()
                    return
                raw = (STATIC / filename).read_bytes()
                self.send_response(HTTPStatus.OK)
                self._headers(content_type, len(raw))
                self.end_headers()
                self.wfile.write(raw)
                return
            return self._json({"error": "接口或资源不存在。"}, HTTPStatus.NOT_FOUND)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:  # pragma: no cover - defensive API boundary
            return self._json({"error": f"服务内部错误：{type(exc).__name__}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:  # noqa: N802
        route = urlsplit(self.path).path
        if route != "/api/review":
            return self._json({"error": "接口不存在。"}, HTTPStatus.NOT_FOUND)
        if not self._origin_is_local():
            return self._json({"error": "请求来源不匹配。"}, HTTPStatus.FORBIDDEN)
        if "application/json" not in self.headers.get("Content-Type", ""):
            return self._json({"error": "Content-Type 必须为 application/json。"}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 32768:
                raise ValueError("请求体大小异常。")
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("请求体必须是 JSON 对象。")
            question = payload.get("question", "")
            draft = payload.get("draft")
            perturbation = payload.get("perturbation", "original")
            if not isinstance(perturbation, str):
                raise ValueError("扰动方式格式错误。")
            result = ENGINE.review(question, draft=draft, perturbation=perturbation)
            return self._json(result)
        except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            return self._json({"error": str(exc) if isinstance(exc, ValueError) else "请求格式有误。"}, HTTPStatus.BAD_REQUEST)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:  # pragma: no cover
            return self._json({"error": f"审校失败：{type(exc).__name__}"}, HTTPStatus.INTERNAL_SERVER_ERROR)


def make_server(host: str = "127.0.0.1", port: int = 0, verbose: bool = False) -> ThreadingHTTPServer:
    class Handler(ReasonTraceHandler):
        _verbose = verbose

    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="思证 ReasonTrace 本地演示服务器")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8768)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    server = make_server(args.host, args.port)
    url = f"http://{args.host}:{server.server_port}"
    print("ReasonTrace 已启动：" + url, flush=True)
    print("仅本地运行；生成器为抽取式草稿，不调用大模型。按 Ctrl+C 结束。", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
