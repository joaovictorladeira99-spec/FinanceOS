"""Servidor HTTP leve sem dependências externas (local + adaptável para Vercel).

Fornece roteamento, contexto por requisição, hash de senhas via scrypt,
sessões opacas em memória no modo local e cookies assinados (HMAC-SHA256)
no modo serverless (Vercel).
"""
import base64
import contextvars
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import re
import secrets
import threading
import time
from contextlib import contextmanager
from datetime import timedelta
from email.message import Message
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlsplit

_context = contextvars.ContextVar("financeos_context")


class Proxy:
    def __init__(self, key):
        object.__setattr__(self, "_key", key)

    def _obj(self):
        return getattr(_context.get(), self._key)

    def __getattr__(self, name):
        return getattr(self._obj(), name)

    def __setattr__(self, name, value):
        setattr(self._obj(), name, value)

    def __contains__(self, key):
        return key in self._obj()

    def __getitem__(self, key):
        return self._obj()[key]

    def __setitem__(self, key, value):
        self._obj()[key] = value


class State(dict):
    __getattr__ = dict.__getitem__
    __setattr__ = dict.__setitem__


class Session(dict):
    permanent = False
    rotate = False

    def clear(self):
        super().clear()
        self.rotate = True


current_app = Proxy("app")
g = Proxy("g")
request = Proxy("request")
session = Proxy("session")


class HTTPException(Exception):
    def __init__(self, code, description):
        self.code = code
        self.description = description
        super().__init__(description)


class Response:
    def __init__(self, data=b"", status=200, content_type="text/html; charset=utf-8"):
        self.data = data.encode("utf-8") if isinstance(data, str) else data
        self.status_code = status
        self.headers = {"Content-Type": content_type}

    def get_json(self):
        return json.loads(self.data)


def jsonify(*args, **kwargs):
    payload = args[0] if args else kwargs
    return Response(
        json.dumps(payload, ensure_ascii=False, allow_nan=False),
        content_type="application/json; charset=utf-8",
    )


def render_template(name):
    path = (current_app.root / "templates" / name).resolve()
    if path.parent != current_app.root / "templates":
        raise HTTPException(404, "Página não encontrada.")
    return path.read_text(encoding="utf-8")


def send_file(stream, mimetype, as_attachment=False, download_name="arquivo"):
    result = Response(stream.getvalue(), content_type=mimetype)
    if as_attachment:
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", download_name)
        result.headers["Content-Disposition"] = f'attachment; filename="{safe_name}"'
    return result


def generate_password_hash(password):
    salt = secrets.token_hex(16)
    result = hashlib.scrypt(
        password.encode("utf-8"),
        salt=bytes.fromhex(salt),
        n=16384,
        r=8,
        p=1,
        dklen=64,
    ).hex()
    return f"scrypt$16384$8$1${salt}${result}"


def check_password_hash(stored, password):
    try:
        method, n, r, p, salt, expected = stored.split("$")
        if method != "scrypt" or (n, r, p) != ("16384", "8", "1") or len(salt) != 32 or len(expected) != 128:
            return False
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt),
            n=16384,
            r=8,
            p=1,
            dklen=64,
        ).hex()
        return hmac.compare_digest(expected, actual)
    except (ValueError, TypeError, AttributeError):
        return False


class Request:
    def __init__(self, method, url, headers, body):
        self.method = method
        self.path = unquote(urlsplit(url).path)
        self.args = {
            k: v[-1]
            for k, v in parse_qs(urlsplit(url).query, keep_blank_values=True).items()
        }
        self.headers = Message()
        for k, v in headers.items():
            self.headers[k] = v
        proto = "https://" if os.environ.get("FINANCEOS_VERCEL") == "1" else "http://"
        self.host_url = proto + self.headers.get("Host", "localhost") + "/"
        self.body = body

    def get_json(self, silent=False):
        try:
            if self.headers.get_content_type() != "application/json":
                return None
            return json.loads(
                self.body,
                parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Constante inválida")),
            )
        except (ValueError, UnicodeError):
            if silent:
                return None
            raise HTTPException(400, "JSON inválido.")


class LocalApp:
    def __init__(self, name):
        self.root = Path(__file__).resolve().parent
        self.config = {}
        self.logger = logging.getLogger("financeos")
        self.routes = []
        self.before = []
        self.after = []
        self.teardown = []
        self.errors = {}
        self.sessions = {}
        self.session_lock = threading.RLock()

    @contextmanager
    def app_context(self, req=None, sess=None):
        token = _context.set(SimpleNamespace(app=self, g=State(), request=req, session=sess))
        try:
            yield
        finally:
            for callback in self.teardown:
                callback(None)
            _context.reset(token)

    def _route(self, method, path):
        converters = {}

        def part(match):
            typ, name = match.group(1), match.group(2)
            converters[name] = int if typ == "int:" else str
            return f"(?P<{name}>[0-9]+)" if typ else f"(?P<{name}>[^/]+)"

        pattern = re.sub(
            r"<(int:)?(\w+)>",
            part,
            re.escape(path).replace("\\<", "<").replace("\\>", ">"),
        )

        def register(fn):
            self.routes.append((method, re.compile("^" + pattern + "$"), converters, fn))
            self.routes.sort(key=lambda route: len(route[2]))
            return fn

        return register

    def get(self, path):
        return self._route("GET", path)

    def post(self, path):
        return self._route("POST", path)

    def put(self, path):
        return self._route("PUT", path)

    def delete(self, path):
        return self._route("DELETE", path)

    def before_request(self, fn):
        self.before.append(fn)
        return fn

    def after_request(self, fn):
        self.after.append(fn)
        return fn

    def teardown_appcontext(self, fn):
        self.teardown.append(fn)
        return fn

    def errorhandler(self, kind):
        def register(fn):
            self.errors[kind] = fn
            return fn

        return register

    def _response(self, result):
        status = None
        if isinstance(result, tuple):
            result, status = result
        if not isinstance(result, Response):
            result = Response(result)
        if status is not None:
            result.status_code = status
        return result

    def dispatch(self, method, url, headers=None, body=b""):
        headers = headers or {"Host": "localhost"}
        req = Request(method, url, headers, body)
        cookie = SimpleCookie()
        try:
            cookie.load(req.headers.get("Cookie", ""))
        except CookieError:
            pass
        cookie_name = self.config.get("SESSION_COOKIE_NAME", "financeos_session")
        sid = cookie[cookie_name].value if cookie_name in cookie else None
        ttl = self.config.get("PERMANENT_SESSION_LIFETIME", timedelta(hours=12)).total_seconds()

        with self.session_lock:
            now = time.monotonic()
            self.sessions = {k: v for k, v in self.sessions.items() if now - v[1] < ttl}
            serverless = os.environ.get("FINANCEOS_VERCEL") == "1"
            if serverless:
                secret = os.environ.get("FINANCEOS_SESSION_SECRET", "")
                if len(secret) < 32:
                    raise RuntimeError("Defina FINANCEOS_SESSION_SECRET com ao menos 32 caracteres.")
                sessdata = {}
                try:
                    encoded, signature = (sid or "").split(".", 1)
                    valid = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).hexdigest()
                    if hmac.compare_digest(valid, signature):
                        record = json.loads(
                            base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
                        )
                        if time.time() - record["iat"] < ttl and isinstance(record["data"], dict):
                            sessdata = record["data"]
                except (ValueError, KeyError, TypeError, UnicodeError):
                    pass
                is_new = not sessdata
                sess = Session(sessdata)
            else:
                is_new = sid not in self.sessions
                if is_new:
                    sid = secrets.token_urlsafe(32)
                sess = Session(self.sessions.get(sid, ({}, now))[0])

            with self.app_context(req, sess):
                try:
                    host = urlsplit(req.host_url).hostname
                    if not serverless and host not in ("127.0.0.1", "localhost", "::1"):
                        raise HTTPException(400, "Host não autorizado. Use 127.0.0.1 ou localhost.")
                    if len(body) > self.config.get("MAX_CONTENT_LENGTH", 32 * 1024 * 1024):
                        raise HTTPException(413, "Requisição acima do limite permitido.")
                    result = None
                    for fn in self.before:
                        result = fn()
                        if result is not None:
                            break
                    if result is None:
                        if req.path.startswith("/static/") and method == "GET":
                            base = self.root / "static"
                            path = (base / req.path[len("/static/"):]).resolve()
                            if not path.is_relative_to(base) or not path.is_file():
                                raise HTTPException(404, "Arquivo não encontrado.")
                            result = Response(
                                path.read_bytes(),
                                content_type=mimetypes.guess_type(str(path))[0]
                                or "application/octet-stream",
                            )
                        else:
                            for verb, pattern, converters, fn in self.routes:
                                match = pattern.fullmatch(req.path)
                                if verb == method and match:
                                    result = fn(
                                        **{
                                            k: converters[k](v)
                                            for k, v in match.groupdict().items()
                                        }
                                    )
                                    break
                    if result is None:
                        raise HTTPException(404, "Rota não encontrada.")
                    response = self._response(result)
                except Exception as error:
                    handler = next(
                        (self.errors[t] for t in type(error).__mro__ if t in self.errors),
                        None,
                    )
                    if handler:
                        response = self._response(handler(error))
                    else:
                        self.logger.exception("Falha no servidor local")
                        response = Response("Falha interna", 500)

                for fn in self.after:
                    response = fn(response)

                if sess.rotate and not serverless:
                    self.sessions.pop(sid, None)
                    sid = secrets.token_urlsafe(32)
                if sess and not serverless:
                    if len(self.sessions) >= 2048 and sid not in self.sessions:
                        oldest = min(self.sessions, key=lambda key: self.sessions[key][1])
                        self.sessions.pop(oldest, None)
                    self.sessions[sid] = (dict(sess), now)
                elif not is_new and not serverless:
                    self.sessions.pop(sid, None)

                if serverless:
                    if sess:
                        record = {"iat": int(time.time()), "data": dict(sess)}
                        encoded = (
                            base64.urlsafe_b64encode(
                                json.dumps(record, separators=(",", ":")).encode()
                            )
                            .decode()
                            .rstrip("=")
                        )
                        sig = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).hexdigest()
                        sid = encoded + "." + sig
                    if sess or not is_new:
                        response.headers["Set-Cookie"] = (
                            f"{cookie_name}={sid if sess else ''}; HttpOnly; Secure; SameSite=Strict; Path=/; "
                            f"Max-Age={int(ttl) if sess else 0}"
                        )
                if not serverless and ((sess and (is_new or sess.rotate)) or sess.rotate):
                    response.headers["Set-Cookie"] = (
                        f"{cookie_name}={sid}; HttpOnly; SameSite=Strict; Path=/; "
                        f"Max-Age={int(ttl) if sess else 0}"
                    )
                return response

    def test_client(self):
        return TestClient(self)


class TestClient:
    """Cliente de teste usando exatamente o mesmo dispatcher HTTP."""

    def __init__(self, app):
        self.app = app
        self.cookie = ""

    def open(self, path, method="GET", json=None, headers=None, data=None):
        hdr = {"Host": "localhost", "Cookie": self.cookie}
        if headers:
            hdr.update(headers)
        body = data or b""
        if json is not None:
            hdr["Content-Type"] = "application/json"
            body = __import__("json").dumps(json).encode()
        result = self.app.dispatch(method, path, hdr, body)
        if "Set-Cookie" in result.headers:
            self.cookie = result.headers["Set-Cookie"].split(";")[0]
        return result

    def get(self, path, **kw):
        return self.open(path, "GET", **kw)

    def post(self, path, **kw):
        return self.open(path, "POST", **kw)

    def put(self, path, **kw):
        return self.open(path, "PUT", **kw)

    def delete(self, path, **kw):
        return self.open(path, "DELETE", **kw)


def make_server(app, port=5080):
    class Handler(BaseHTTPRequestHandler):
        server_version = "FinanceOSProLocal"
        sys_version = ""

        def setup(self):
            super().setup()
            self.connection.settimeout(15)

        def handle_api(self):
            try:
                if self.headers.get("Transfer-Encoding"):
                    self.send_error(400, "Transfer-Encoding not supported")
                    return
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) > 1:
                    self.send_error(400)
                    return
                raw = lengths[0] if lengths else "0"
                if not raw.isdigit():
                    self.send_error(400)
                    return
                length = int(raw)
                if length > app.config.get("MAX_CONTENT_LENGTH", 32 * 1024 * 1024):
                    self.send_error(413)
                    return
                body = self.rfile.read(length)
                if len(body) != length:
                    self.send_error(400)
                    return
                response = app.dispatch(self.command, self.path, dict(self.headers), body)
                self.send_response(response.status_code)
                for key, value in response.headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(response.data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(response.data)
                self.close_connection = True
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                self.close_connection = True

        do_GET = do_POST = do_PUT = do_DELETE = handle_api

        def log_message(self, fmt, *args):
            app.logger.info("%s %s", self.command, urlsplit(self.path).path)

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    return Server(("127.0.0.1", port), Handler)
