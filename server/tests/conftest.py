import pytest
from fastapi.testclient import TestClient

from server.app import create_app


@pytest.fixture
def database(tmp_path):
    return tmp_path / "db" / "test.sqlite3"


@pytest.fixture
def static_root(tmp_path):
    root = tmp_path / "public"
    root.mkdir()
    (root / "index.html").write_text("<!doctype html><title>Confinamento</title>", encoding="utf-8")
    (root / "sw.js").write_text("// service worker", encoding="utf-8")
    (root / "manifest.webmanifest").write_text('{"name":"Confinamento"}', encoding="utf-8")
    (root / "icons").mkdir()
    (root / "fonts").mkdir()
    (root / "icons" / "icon-192.png").write_bytes(b"example")
    (root / "fonts" / "local.woff2").write_bytes(b"example")
    (root / "private.txt").write_text("not public", encoding="utf-8")
    return root


@pytest.fixture
def client(monkeypatch, database, static_root):
    monkeypatch.setenv("GMD_SETUP_KEY", "chave-de-teste")
    monkeypatch.delenv("GMD_CORS_ORIGINS", raising=False)
    with TestClient(create_app(database_path=database, static_dir=static_root)) as instance:
        yield instance


@pytest.fixture
def owner(client):
    response = client.post("/api/auth/register", json={
        "nome": "Dona Ana", "login": "ana", "senha": "senha-teste-123",
        "fazenda": "Fazenda A", "chave": "chave-de-teste", "aparelho": "Celular",
    })
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def headers(owner):
    return {"Authorization": "Bearer " + owner["token"]}


@pytest.fixture
def member(client, headers):
    invitation = client.get("/api/me", headers=headers).json()["convite"]
    response = client.post("/api/auth/register", json={
        "nome": "Beto", "login": "beto", "senha": "senha-teste-456", "convite": invitation,
    })
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def other_farm(client):
    response = client.post("/api/auth/register", json={
        "nome": "Clara", "login": "clara", "senha": "senha-teste-789",
        "fazenda": "Fazenda B", "chave": "chave-de-teste",
    })
    assert response.status_code == 200, response.text
    return response.json()
