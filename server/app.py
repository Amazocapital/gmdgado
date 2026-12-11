"""API e lista branca de arquivos públicos; execute uvicorn server.app:app."""

import hmac
import json
import os
import re
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from .auth import (DUMMY_HASH, auth_response, authenticate, create_farm, create_user,
                   device_field, error, hash_password, normalize_login, password_field,
                   public_user, text_field, unique_invite, verify_password)
from .assinaturas import registrar as registrar_assinaturas
from .db import connect, db_path, init_db, now_ms, transaction
from .sync import ASSIGNABLE_ROLES, COLLECTIONS, check_role, synchronize, validate_sync

MAX_BODY_BYTES = 2 * 1024 * 1024
LOGIN_WINDOW_MS = 15 * 60 * 1000
ROOT = Path(__file__).resolve().parent.parent


def is_api(path):
    return path == "/api" or path.startswith("/api/")


def route_path(scope):
    path = scope["path"]
    root = scope.get("root_path", "").rstrip("/")
    if root and (path == root or path.startswith(root + "/")):
        return path[len(root):] or "/"
    return path


def error_response(status, message, api=True):
    headers = {"X-Content-Type-Options": "nosniff"}
    if api:
        headers["Cache-Control"] = "no-store"
    if status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse({"erro": message}, status_code=status, headers=headers)


class SafetyMiddleware:
    """ASGI: limita a leitura antes do parser, mesmo sem Content-Length."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        api = is_api(route_path(scope))

        async def safe_send(message):
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", [])
                           if k.lower() != b"x-content-type-options"
                           and not (api and k.lower() == b"cache-control")]
                headers.append((b"x-content-type-options", b"nosniff"))
                if api:
                    headers.append((b"cache-control", b"no-store"))
                message = dict(message, headers=headers)
            await send(message)

        if api:
            lengths = [value for key, value in scope.get("headers", []) if key.lower() == b"content-length"]
            try:
                if lengths and (len(lengths) != 1 or not lengths[0].isdigit()):
                    raise ValueError
                if lengths and int(lengths[0]) > MAX_BODY_BYTES:
                    await error_response(413, "O corpo da requisição pode ter no máximo 2 MB.")(scope, receive, safe_send)
                    return
            except ValueError:
                await error_response(400, "Cabeçalho Content-Length inválido.")(scope, receive, safe_send)
                return
            chunks = []
            total = 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                total += len(chunk)
                if total > MAX_BODY_BYTES:
                    await error_response(413, "O corpo da requisição pode ter no máximo 2 MB.")(scope, receive, safe_send)
                    return
                chunks.append(chunk)
                if not message.get("more_body", False):
                    break
            body = b"".join(chunks)
            delivered = False

            async def replay():
                nonlocal delivered
                if delivered:
                    return await receive()
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}

            await self.app(scope, replay, safe_send)
        else:
            await self.app(scope, receive, safe_send)


class JSONCORSMiddleware(CORSMiddleware):
    def preflight_response(self, request_headers):
        response = super().preflight_response(request_headers)
        if response.status_code >= 400:
            headers = {key: value for key, value in response.headers.items()
                       if key.lower() not in ("content-length", "content-type")}
            response = JSONResponse({"erro": "Origem, método ou cabeçalhos CORS não permitidos."},
                                    status_code=response.status_code, headers=headers)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response


def reject_constant(value):
    raise ValueError("Constante JSON inválida")


def bounded_integer(value):
    # Mesmo limite seguro nas versões 3.10 anteriores ao limite do próprio Python.
    if len(value.lstrip("-")) > 4300:
        raise ValueError("Inteiro JSON excessivamente grande")
    return int(value)


def decode_json(body):
    return json.loads(body, parse_constant=reject_constant, parse_int=bounded_integer)


async def json_body(request: Request):
    status = 400 if route_path(request.scope).rstrip("/") == "/api/sync" else 422
    try:
        value = await run_in_threadpool(decode_json, await request.body())
    except (ValueError, UnicodeError, RecursionError):
        error(status, "Envie um corpo JSON válido.")
    if not isinstance(value, dict):
        error(status, "O corpo da requisição deve ser um objeto JSON.")
    return value


def create_app(database_path=None, static_dir=None):
    database_path = Path(database_path) if database_path is not None else db_path()
    static_root = Path(static_dir or os.environ.get("GMD_STATIC_DIR") or ROOT).resolve()
    setup_key = os.environ.get("GMD_SETUP_KEY", "")

    @asynccontextmanager
    async def lifespan(application):
        init_db(database_path)
        yield

    application = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                          redirect_slashes=False)
    application.state.database_path = database_path
    origins = [origin.strip() for origin in os.environ.get("GMD_CORS_ORIGINS", "").split(",") if origin.strip()]
    application.add_middleware(SafetyMiddleware)
    if origins:
        application.add_middleware(JSONCORSMiddleware, allow_origins=origins,
                                   allow_methods=["GET", "POST", "OPTIONS"],
                                   allow_headers=["Authorization", "Content-Type"])

    @application.exception_handler(StarletteHTTPException)
    async def http_error(request, exc):
        messages = {404: "Recurso não encontrado.", 405: "Método não permitido."}
        message = exc.detail if isinstance(exc.detail, str) else "Requisição inválida."
        if message in ("Not Found", "Method Not Allowed"):
            message = messages[exc.status_code]
        response = error_response(exc.status_code, message, is_api(route_path(request.scope)))
        if exc.headers:
            response.headers.update(exc.headers)
        return response

    @application.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return error_response(422, "Dados inválidos na requisição.", is_api(route_path(request.scope)))

    @application.exception_handler(Exception)
    async def unexpected_error(request, exc):
        if isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc).lower():
            response = error_response(503, "Banco ocupado. Tente novamente em instantes.", is_api(route_path(request.scope)))
        else:
            response = error_response(500, "Erro interno do servidor.", is_api(route_path(request.scope)))
        # O ServerErrorMiddleware fica fora do CORSMiddleware do FastAPI.
        origin = request.headers.get("origin")
        if origin and (origin in origins or "*" in origins):
            response.headers["Access-Control-Allow-Origin"] = "*" if "*" in origins else origin
            response.headers["Vary"] = "Origin"
        return response

    @application.get("/api/health")
    def health():
        return {"ok": True, "agora": now_ms()}

    @application.post("/api/auth/register")
    def register(body: dict = Depends(json_body)):
        name = text_field(body, "nome")
        login = normalize_login(body)
        password = password_field(body)
        device = device_field(body)
        invitation = body.get("convite")
        if invitation is not None:
            invitation = text_field(body, "convite", 8, 8, status=400)
        else:
            supplied_key = body.get("chave")
            if not setup_key or not isinstance(supplied_key, str):
                error(403, "Cadastro de fazenda não autorizado.")
            try:
                correct_key = hmac.compare_digest(supplied_key.encode("utf-8"), setup_key.encode("utf-8"))
            except UnicodeError:
                correct_key = False
            if not correct_key:
                error(403, "Cadastro de fazenda não autorizado.")
            farm_name = text_field(body, "fazenda", 1, 120)
        with connect(database_path) as conn, transaction(conn):
            if invitation is not None:
                farm = conn.execute("SELECT id FROM farms WHERE convite = ?", (invitation,)).fetchone()
                if not farm:
                    error(400, "Convite inválido.")
                farm_id, role = farm["id"], "membro"
            else:
                farm_id, role = create_farm(conn, farm_name), "dono"
            if conn.execute("SELECT 1 FROM users WHERE login = ?", (login,)).fetchone():
                error(409, "Este login já está em uso.")
            user_id = create_user(conn, farm_id, name, login, hash_password(password), role)
            return auth_response(conn, user_id, device)

    @application.post("/api/auth/login")
    def login_user(request: Request, body: dict = Depends(json_body)):
        login = normalize_login(body)
        password = text_field(body, "senha", 0, MAX_BODY_BYTES, trim=False)
        device = device_field(body)
        ip = request.client.host if request.client else "desconhecido"
        with connect(database_path) as conn, transaction(conn):
            cutoff = now_ms() - LOGIN_WINDOW_MS
            conn.execute("DELETE FROM login_failures WHERE criado_em <= ?", (cutoff,))
            login_count = conn.execute("SELECT COUNT(*) FROM login_failures WHERE login = ?", (login,)).fetchone()[0]
            ip_count = conn.execute("SELECT COUNT(*) FROM login_failures WHERE ip = ?", (ip,)).fetchone()[0]
            if login_count >= 10 or ip_count >= 30:
                error(429, "Muitas tentativas. Aguarde 15 minutos e tente novamente.")
            user = conn.execute("SELECT * FROM users WHERE login = ?", (login,)).fetchone()
            valid = verify_password(password, user["password_hash"] if user else DUMMY_HASH)
            if user and user["ativo"] and valid:
                return auth_response(conn, user["id"], device)
            conn.execute("INSERT INTO login_failures(login, ip, criado_em) VALUES (?, ?, ?)", (login, ip, now_ms()))
        # Fora da transação para persistir a falha antes de devolver 401.
        error(401, "Login ou senha inválidos.")

    @application.post("/api/auth/logout")
    def logout(request: Request):
        with connect(database_path) as conn, transaction(conn):
            _, digest = authenticate(request, conn)
            conn.execute("DELETE FROM tokens WHERE token_hash = ?", (digest,))
        return {"ok": True}

    @application.post("/api/auth/senha")
    def change_password(request: Request, body: dict = Depends(json_body)):
        current = text_field(body, "atual", 0, MAX_BODY_BYTES, trim=False)
        new = password_field(body, "nova")
        with connect(database_path) as conn, transaction(conn):
            user, digest = authenticate(request, conn)
            if not verify_password(current, user["password_hash"]):
                error(400, "Senha atual inválida.")
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new), user["id"]))
            conn.execute("DELETE FROM tokens WHERE user_id = ? AND token_hash <> ?", (user["id"], digest))
        return {"ok": True}

    @application.get("/api/me")
    def me(request: Request):
        with connect(database_path) as conn, transaction(conn):
            user, _ = authenticate(request, conn)
            farm = conn.execute("SELECT * FROM farms WHERE id = ?", (user["farm_id"],)).fetchone()
            members = conn.execute("SELECT id, nome, login, papel, ativo FROM users WHERE farm_id = ? ORDER BY nome, id",
                                   (user["farm_id"],)).fetchall()
            return {"user": public_user(user), "farm": {"id": farm["id"], "nome": farm["nome"]},
                    "membros": [dict(row, ativo=bool(row["ativo"])) for row in members],
                    "convite": farm["convite"] if user["papel"] == "dono" else None}

    @application.post("/api/farm/convite")
    def rotate_invite(request: Request):
        with connect(database_path) as conn, transaction(conn):
            user, _ = authenticate(request, conn, owner=True)
            code = unique_invite(conn)
            conn.execute("UPDATE farms SET convite = ? WHERE id = ?", (code, user["farm_id"]))
        return {"convite": code}

    @application.post("/api/farm/membros/{user_id}/remover")
    def remove_member(user_id: str, request: Request):
        with connect(database_path) as conn, transaction(conn):
            user, _ = authenticate(request, conn, owner=True)
            if user_id == user["id"]:
                error(400, "Você não pode remover a si mesmo.")
            target = conn.execute("SELECT id FROM users WHERE id = ? AND farm_id = ?", (user_id, user["farm_id"])).fetchone()
            if not target:
                error(404, "Membro não encontrado.")
            conn.execute("UPDATE users SET ativo = 0 WHERE id = ?", (user_id,))
            conn.execute("DELETE FROM tokens WHERE user_id = ?", (user_id,))
            conn.execute("UPDATE farms SET convite = ? WHERE id = ?", (unique_invite(conn), user["farm_id"]))
        return {"ok": True}

    @application.post("/api/farm/membros/{user_id}/papel")
    def set_member_role(user_id: str, request: Request, body: dict = Depends(json_body)):
        role = body.get("papel")
        with connect(database_path) as conn, transaction(conn):
            user, _ = authenticate(request, conn, owner=True)
            if not isinstance(role, str) or role not in ASSIGNABLE_ROLES:
                error(400, "Papel inválido. Use membro, tratador ou consulta.")
            if user_id == user["id"]:
                error(400, "Você não pode alterar o seu próprio acesso.")
            target = conn.execute("SELECT id, papel FROM users WHERE id = ? AND farm_id = ? AND ativo = 1",
                                  (user_id, user["farm_id"])).fetchone()
            if not target:
                error(404, "Membro não encontrado.")
            if target["papel"] == "dono":
                error(400, "O acesso de outro dono não pode ser alterado.")
            # Não revoga tokens: o papel é lido do banco a cada requisição.
            conn.execute("UPDATE users SET papel = ? WHERE id = ?", (role, user_id))
        return {"ok": True}

    @application.post("/api/sync")
    def sync(request: Request, body: dict = Depends(json_body)):
        since, changes = validate_sync(body)
        with connect(database_path) as conn, transaction(conn):
            user, _ = authenticate(request, conn)
            check_role(user["papel"], changes)
            result = synchronize(conn, user, since, changes)
            result["papel"] = user["papel"]
        # Renderização na thread do endpoint, após liberar a transação.
        return JSONResponse(result)

    @application.get("/api/export")
    def export(request: Request):
        with connect(database_path) as conn, transaction(conn):
            user, _ = authenticate(request, conn)
            revision = conn.execute("SELECT rev FROM farms WHERE id = ?", (user["farm_id"],)).fetchone()["rev"]
            cols = {col: [] for col in COLLECTIONS}
            for row in conn.execute("SELECT col, data FROM records WHERE farm_id = ? AND deleted = 0 ORDER BY rev",
                                    (user["farm_id"],)):
                cols[row["col"]].append(json.loads(row["data"]))
        return JSONResponse({"rev": revision, "cols": cols})

    registrar_assinaturas(application, database_path)

    def static_file(name, folder=None):
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,255}", name) or ".." in name or name == ".":
            error(404, "Arquivo não encontrado.")
        path = static_root / folder / name if folder else static_root / name
        # Recusa também symlinks que possam escapar da lista branca.
        if path.resolve() != path or not path.is_file():
            error(404, "Arquivo não encontrado.")
        cache = "public, max-age=31536000, immutable" if folder else "no-cache"
        media_type = "application/manifest+json" if name == "manifest.webmanifest" else None
        if name == "sw.js":
            media_type = "text/javascript"
        elif folder == "fonts":
            media_type = {".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf",
                          ".otf": "font/otf"}.get(path.suffix.lower())
        return FileResponse(path, media_type=media_type, headers={"Cache-Control": cache})

    @application.api_route("/", methods=["GET", "HEAD"])
    @application.api_route("/index.html", methods=["GET", "HEAD"])
    def index():
        return static_file("index.html")

    @application.api_route("/assinar/{token}", methods=["GET", "HEAD"])
    def signing_page(token: str):
        # página pública da assinatura; o token é conferido pela API que ela chama
        response = static_file("assinar.html")
        response.headers["X-Robots-Tag"] = "noindex"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @application.api_route("/sw.js", methods=["GET", "HEAD"])
    def service_worker():
        return static_file("sw.js")

    @application.api_route("/manifest.webmanifest", methods=["GET", "HEAD"])
    def manifest():
        return static_file("manifest.webmanifest")

    @application.api_route("/icons/{filename}", methods=["GET", "HEAD"])
    def icon(filename: str):
        return static_file(filename, "icons")

    @application.api_route("/fonts/{filename}", methods=["GET", "HEAD"])
    def font(filename: str):
        return static_file(filename, "fonts")

    return application


app = create_app()
