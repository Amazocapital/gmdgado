import hashlib

import pytest
from fastapi.testclient import TestClient

from server import auth
from server.app import create_app
from server.db import connect, now_ms


def bearer(session):
    return {"Authorization": "Bearer " + session["token"]}


def test_health_and_register(client, owner, headers, database):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["ok"] is True
    assert abs(health.json()["agora"] - now_ms()) < 5000
    assert owner["user"]["papel"] == "dono"
    assert owner["farm"]["nome"] == "Fazenda A"
    profile = client.get("/api/me", headers=headers).json()
    assert len(profile["convite"]) == 8
    assert set(profile["convite"]) <= set(auth.INVITE_ALPHABET)
    assert profile["membros"] == [dict(owner["user"], ativo=True)]
    with connect(database) as conn:
        row = conn.execute("SELECT * FROM tokens").fetchone()
        assert row["token_hash"] == hashlib.sha256(owner["token"].encode()).hexdigest()
        assert row["aparelho"] == "Celular"
        assert row["ultimo_uso"] >= row["criado_em"]
        password = conn.execute("SELECT password_hash FROM users").fetchone()[0]
        assert "senha-teste" not in password
        assert auth.verify_password("senha-teste-123", password)


@pytest.mark.parametrize("key", [None, "errada"])
def test_wrong_or_missing_setup_key(client, database, key):
    body = {"nome": "Nome", "login": "teste", "senha": "senha1234", "fazenda": "F"}
    if key is not None:
        body["chave"] = key
    assert client.post("/api/auth/register", json=body).status_code == 403
    with connect(database) as conn:
        assert conn.execute("SELECT count(*) FROM farms").fetchone()[0] == 0


def test_setup_disabled(monkeypatch, database, static_root):
    monkeypatch.delenv("GMD_SETUP_KEY", raising=False)
    with TestClient(create_app(database_path=database, static_dir=static_root)) as client:
        response = client.post("/api/auth/register", json={
            "nome": "Nome", "login": "teste", "senha": "senha1234", "fazenda": "F", "chave": "qualquer",
        })
    assert response.status_code == 403


def test_invite_and_normalized_unique_login(client, owner, headers, member, database):
    assert member["farm"] == owner["farm"]
    assert member["user"]["papel"] == "membro"
    assert client.get("/api/me", headers=bearer(member)).json()["convite"] is None
    duplicate = client.post("/api/auth/register", json={
        "nome": "Outra", "login": " ANA ", "senha": "senha1234", "fazenda": "Outra", "chave": "chave-de-teste",
    })
    assert duplicate.status_code == 409
    with connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM farms").fetchone()[0] == 1
    assert client.post("/api/auth/register", json={
        "nome": "Outra", "login": "outra", "senha": "senha1234", "convite": "ABCDEFGH",
    }).status_code == 400
    assert client.post("/api/auth/login", json={"login": " ANA ", "senha": "senha-teste-123"}).status_code == 200


@pytest.mark.parametrize("field,value", [("nome", ""), ("nome", "a" * 61), ("login", "ab"),
                                          ("login", "a" * 61), ("senha", "curta"), ("login", 123)])
def test_register_validation(client, field, value):
    body = {"nome": "Nome", "login": "teste", "senha": "senha1234", "fazenda": "F", "chave": "chave-de-teste"}
    body[field] = value
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 422
    assert set(response.json()) == {"erro"}


def test_login_failure_limit_and_window(client, owner, database):
    for _ in range(10):
        response = client.post("/api/auth/login", json={"login": "ana", "senha": "errada"})
        assert response.status_code == 401
        assert response.json() == {"erro": "Login ou senha inválidos."}
    assert client.post("/api/auth/login", json={"login": "ANA", "senha": "senha-teste-123"}).status_code == 429
    with connect(database) as conn:
        conn.execute("UPDATE login_failures SET criado_em = ?", (now_ms() - 901_000,))
    assert client.post("/api/auth/login", json={"login": "ana", "senha": "senha-teste-123"}).status_code == 200


def test_login_ip_limit(client):
    for index in range(30):
        assert client.post("/api/auth/login", json={"login": "unknown-%d" % index, "senha": "errada"}).status_code == 401
    assert client.post("/api/auth/login", json={"login": "another", "senha": "errada"}).status_code == 429


def test_missing_login_still_uses_scrypt(client, monkeypatch):
    calls = []
    derive = auth._derive

    def tracked(password, salt):
        calls.append(salt)
        return derive(password, salt)

    monkeypatch.setattr(auth, "_derive", tracked)
    assert client.post("/api/auth/login", json={"login": "unknown", "senha": "errada"}).status_code == 401
    assert len(calls) == 1


def test_logout_and_change_password_revoke_tokens(client, owner, headers):
    second = client.post("/api/auth/login", json={"login": "ana", "senha": "senha-teste-123"}).json()
    assert client.post("/api/auth/senha", headers=headers, json={"atual": "errada", "nova": "nova-senha123"}).status_code == 400
    assert client.get("/api/me", headers=bearer(second)).status_code == 200
    assert client.post("/api/auth/senha", headers=headers, json={"atual": "senha-teste-123", "nova": "nova-senha123"}).json() == {"ok": True}
    assert client.get("/api/me", headers=bearer(second)).status_code == 401
    assert client.get("/api/me", headers=headers).status_code == 200
    assert client.post("/api/auth/login", json={"login": "ana", "senha": "senha-teste-123"}).status_code == 401
    assert client.post("/api/auth/login", json={"login": "ana", "senha": "nova-senha123"}).status_code == 200
    assert client.post("/api/auth/logout", headers=headers).json() == {"ok": True}
    assert client.get("/api/me", headers=headers).status_code == 401
    assert client.post("/api/auth/logout", headers=headers).status_code == 401


def test_remove_member_and_authorization(client, owner, headers, member, other_farm):
    old_invite = client.get("/api/me", headers=headers).json()["convite"]
    path = "/api/farm/membros/%s/remover" % member["user"]["id"]
    assert client.post(path, headers=bearer(member)).status_code == 403
    assert client.post(path, headers=bearer(other_farm)).status_code == 404
    assert client.post("/api/farm/membros/%s/remover" % owner["user"]["id"], headers=headers).status_code == 400
    assert client.post(path, headers=headers).json() == {"ok": True}
    assert client.get("/api/me", headers=bearer(member)).status_code == 401
    assert client.post("/api/auth/login", json={"login": "beto", "senha": "senha-teste-456"}).json() == {"erro": "Login ou senha inválidos."}
    members = client.get("/api/me", headers=headers).json()["membros"]
    assert next(item for item in members if item["id"] == member["user"]["id"])["ativo"] is False
    assert client.post("/api/auth/register", json={
        "nome": "Beto outra conta", "login": "beto2", "senha": "senha1234", "convite": old_invite,
    }).status_code == 400


def test_invalid_invite_does_not_reveal_existing_login(client, owner):
    body = {"nome": "Teste", "login": "ana", "senha": "senha1234", "convite": "ABCDEFGH"}
    known = client.post("/api/auth/register", json=body)
    body["login"] = "unknown"
    unknown = client.post("/api/auth/register", json=body)
    assert known.status_code == unknown.status_code == 400
    assert known.json() == unknown.json()


def test_rotate_invite(client, headers, member):
    old = client.get("/api/me", headers=headers).json()["convite"]
    assert client.post("/api/farm/convite", headers=bearer(member)).status_code == 403
    new = client.post("/api/farm/convite", headers=headers).json()["convite"]
    assert new != old
    body = {"nome": "Novo", "login": "novo", "senha": "senha1234", "convite": old}
    assert client.post("/api/auth/register", json=body).status_code == 400
    body["convite"] = new
    assert client.post("/api/auth/register", json=body).status_code == 200


@pytest.mark.parametrize("method,path,body", [
    ("get", "/api/me", None), ("get", "/api/export", None),
    ("post", "/api/sync", {"since": 0, "changes": []}),
    ("post", "/api/auth/logout", None), ("post", "/api/auth/senha", {"atual": "abc", "nova": "12345678"}),
    ("post", "/api/farm/convite", None), ("post", "/api/farm/membros/any/remover", None),
])
def test_all_authenticated_routes_reject_revoked(client, headers, method, path, body):
    client.post("/api/auth/logout", headers=headers)
    response = client.request(method, path, headers=headers, **({"json": body} if body is not None else {}))
    assert response.status_code == 401
    assert set(response.json()) == {"erro"}
