import asyncio

import pytest
from fastapi.testclient import TestClient

from server.app import MAX_BODY_BYTES, SafetyMiddleware, create_app
from server.db import connect, init_db


@pytest.mark.parametrize("path", ["/", "/index.html", "/sw.js"])
def test_static_no_cache(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-cache"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    if path != "/sw.js":
        assert "Confinamento" in response.text


def test_manifest_assets_and_missing(client):
    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.headers["Content-Type"] == "application/manifest+json"
    for path in ["/icons/icon-192.png", "/fonts/local.woff2"]:
        response = client.get(path)
        assert response.status_code == 200
        assert "max-age=31536000" in response.headers["Cache-Control"]
    assert client.get("/icons/missing.png").status_code == 404
    assert client.head("/").status_code == 200
    assert client.head("/").content == b""
    assert client.get("/fonts/local.woff2").headers["Content-Type"] == "font/woff2"


@pytest.mark.parametrize("path", [
    "/server/app.py", "/.git/config", "/private.txt", "/README.md", "/server/data/gmd.sqlite3",
    "/icons/../server/app.py", "/icons/%2e%2e/private.txt", "/icons/%2e%2e%2fprivate.txt",
    "/icons/%2e%2e%5cprivate.txt", "/icons/sub/file.png", "/icons/icon..png", "/fonts/%2e%2e",
    "/icons/C%3Aprivate.txt", "/docs", "/openapi.json",
])
def test_static_whitelist_blocks_traversal(client, path):
    assert client.get(path).status_code == 404


def test_static_symlink_is_not_followed(client, static_root, tmp_path):
    target = tmp_path / "secret.txt"
    target.write_text("secret", encoding="utf-8")
    link = static_root / "icons" / "secret.txt"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Criação de symlink indisponível nesta conta Windows")
    assert client.get("/icons/secret.txt").status_code == 404


@pytest.mark.parametrize("method,path,kwargs,status", [
    ("GET", "/api/unknown", {}, 404), ("POST", "/api/health", {}, 405),
    ("POST", "/api/auth/login", {"json": {}}, 422),
    ("POST", "/api/auth/login", {"content": b"["}, 422),
    ("POST", "/api/sync", {"content": b"["}, 400),
    ("POST", "/api/sync", {"content": b'{"since": 0, "changes": [], "x": NaN}'}, 400),
])
def test_api_errors_have_json_and_headers(client, method, path, kwargs, status):
    response = client.request(method, path, **kwargs)
    assert response.status_code == status
    assert set(response.json()) == {"erro"}
    assert isinstance(response.json()["erro"], str)
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def test_body_limit_claimed_actual_and_chunked(client):
    cases = [
        {"headers": {"Content-Length": str(MAX_BODY_BYTES + 1)}, "content": b"{}"},
        {"headers": {"Content-Length": "2"}, "content": b"x" * (MAX_BODY_BYTES + 1)},
        {"content": iter([b"x" * MAX_BODY_BYTES, b"x"])},
    ]
    for kwargs in cases:
        response = client.post("/api/sync", **kwargs)
        assert response.status_code == 413
        assert set(response.json()) == {"erro"}
        assert response.headers["Cache-Control"] == "no-store"
    assert client.post("/api/sync", headers={"Content-Length": "garbage"}, content=b"{}").status_code == 400


def test_streaming_limit_stops_before_reading_remainder():
    reads = []
    sent = []

    async def application(scope, receive, send):
        pytest.fail("Requisição grande chegou à aplicação")

    async def receive():
        reads.append(1)
        return {"type": "http.request", "body": b"x" * (1024 * 1024), "more_body": True}

    async def send(message):
        sent.append(message)

    asyncio.run(SafetyMiddleware(application)({"type": "http", "path": "/api/sync", "headers": []}, receive, send))
    assert len(reads) == 3
    assert sent[0]["status"] == 413


def test_cors_configured_only_when_requested(monkeypatch, database, static_root):
    monkeypatch.setenv("GMD_CORS_ORIGINS", "capacitor://localhost, https://app.example")
    with TestClient(create_app(database_path=database, static_dir=static_root)) as client:
        response = client.options("/api/sync", headers={
            "Origin": "capacitor://localhost", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        })
        assert response.status_code == 200
        assert response.headers["Access-Control-Allow-Origin"] == "capacitor://localhost"
        assert response.headers["Cache-Control"] == "no-store"
        denied = client.get("/api/health", headers={"Origin": "https://other.example"})
        assert "Access-Control-Allow-Origin" not in denied.headers
        denied_preflight = client.options("/api/sync", headers={
            "Origin": "https://other.example", "Access-Control-Request-Method": "POST",
        })
        assert denied_preflight.status_code == 400
        assert set(denied_preflight.json()) == {"erro"}
        assert denied_preflight.headers["Cache-Control"] == "no-store"
        too_big = client.post("/api/sync", headers={
            "Origin": "capacitor://localhost", "Content-Length": str(MAX_BODY_BYTES + 1),
        }, content=b"{}")
        assert too_big.status_code == 413
        assert too_big.headers["Access-Control-Allow-Origin"] == "capacitor://localhost"


def test_internal_error_is_generic(monkeypatch, database, static_root):
    monkeypatch.setenv("GMD_CORS_ORIGINS", "capacitor://localhost")
    with TestClient(create_app(database_path=database, static_dir=static_root), raise_server_exceptions=False) as client:
        def broken():
            raise RuntimeError("internal detail should not leak")

        monkeypatch.setattr("server.app.now_ms", broken)
        response = client.get("/api/health", headers={"Origin": "capacitor://localhost"})
        assert response.status_code == 500
        assert response.json() == {"erro": "Erro interno do servidor."}
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert response.headers["Access-Control-Allow-Origin"] == "capacitor://localhost"


def test_root_path_keeps_api_body_limit_and_error_contract(database, static_root):
    app = create_app(database_path=database, static_dir=static_root)
    with TestClient(app, root_path="/gmd") as client:
        response = client.get("/gmd/api/health")
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        assert client.post("/gmd/api/sync", content=b"[").status_code == 400
        oversized = client.post("/gmd/api/sync", content=b"x" * (MAX_BODY_BYTES + 1))
        assert oversized.status_code == 413
        assert oversized.headers["Cache-Control"] == "no-store"


def test_enormous_integer_rejected_even_without_interpreter_limit(client, monkeypatch):
    import sys

    previous = getattr(sys, "get_int_max_str_digits", lambda: None)()
    try:
        if previous is not None:
            sys.set_int_max_str_digits(0)
        body = b'{"since": 0, "changes": [], "x": ' + b"1" * 100_000 + b"}"
        assert client.post("/api/sync", content=body).status_code == 400
    finally:
        if previous is not None:
            sys.set_int_max_str_digits(previous)


def test_schema_idempotent_wal_and_foreign_keys(database):
    init_db(database)
    init_db(database)
    with connect(database) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 15000
        assert conn.execute("SELECT value FROM meta WHERE key = ?", ("schema_version",)).fetchone()[0] == "1"
