import sqlite3

import pytest

from server.auth import verify_password
from server.db import connect
from server.manage import backup_database, main


def test_cli_create_list_reset_backup(monkeypatch, database, tmp_path, capsys):
    monkeypatch.setenv("GMD_DB", str(database))
    passwords = iter(["senha-inicial", "senha-inicial"])
    monkeypatch.setattr("server.manage.getpass.getpass", lambda _: next(passwords))
    assert main(["criar-fazenda", "Minha Fazenda", "--dono-nome", "Ana", "--dono-login", " ANA "]) == 0
    assert main(["listar"]) == 0
    output = capsys.readouterr().out
    assert "Minha Fazenda | Ana | ana | dono | ativo" in output
    assert "senha-inicial" not in output
    with connect(database) as conn:
        user = conn.execute("SELECT * FROM users").fetchone()
        assert verify_password("senha-inicial", user["password_hash"])
        conn.execute("INSERT INTO tokens VALUES (?, ?, ?, ?, ?)", ("dummy", user["id"], 1, 1, None))
    assert main(["redefinir-senha", "ana", "--senha", "senha-alterada"]) == 0
    with connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM tokens").fetchone()[0] == 0
        assert verify_password("senha-alterada", conn.execute("SELECT password_hash FROM users").fetchone()[0])
    backup = tmp_path / "backup.sqlite3"
    assert main(["backup", str(backup)]) == 0
    with sqlite3.connect(str(backup)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT login FROM users").fetchone()[0] == "ana"
    with pytest.raises(FileExistsError):
        backup_database(database, backup)
    with pytest.raises(ValueError):
        backup_database(database, database)


def test_cli_duplicate_login_rolls_back_new_farm(monkeypatch, database):
    monkeypatch.setenv("GMD_DB", str(database))
    args = ["criar-fazenda", "Fazenda", "--dono-nome", "Ana", "--dono-login", "ana", "--senha", "senha1234"]
    assert main(args) == 0
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert exc.value.code == 1
    with connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM farms").fetchone()[0] == 1


def test_backup_missing_source_does_not_create_empty_db(monkeypatch, database, tmp_path):
    monkeypatch.setenv("GMD_DB", str(database))
    destination = tmp_path / "backup.sqlite3"
    with pytest.raises(SystemExit):
        main(["backup", str(destination)])
    assert not database.exists()
    assert not destination.exists()


def test_backup_includes_committed_wal(database, tmp_path):
    from server.db import init_db

    init_db(database)
    with connect(database) as conn:
        conn.execute("PRAGMA wal_autocheckpoint = 0")
        conn.execute("INSERT INTO farms(id, nome, convite) VALUES (?, ?, ?)", ("farm", "No WAL", "ABCDEFGH"))
        assert database.with_name(database.name + "-wal").stat().st_size > 0
        backup = backup_database(database, tmp_path / "live-backup.sqlite3")
        with sqlite3.connect(str(backup)) as copied:
            assert copied.execute("SELECT nome FROM farms WHERE id = ?", ("farm",)).fetchone()[0] == "No WAL"


def test_cli_criar_token_autentica_sem_senha(monkeypatch, database, capsys, client):
    monkeypatch.setenv("GMD_DB", str(database))
    assert main(["criar-fazenda", "Fazenda", "--dono-nome", "Ana", "--dono-login", "ana", "--senha", "senha1234"]) == 0
    assert main(["criar-usuario", "robo", "--nome", "IA", "--senha", "senha1234"]) == 0
    capsys.readouterr()
    assert main(["criar-token", "robo", "--aparelho", "MCP"]) == 0
    token = capsys.readouterr().out.strip()
    assert len(token) >= 40 and "\n" not in token
    response = client.post("/api/sync", json={"since": 0, "changes": []}, headers={"Authorization": "Bearer " + token})
    assert response.status_code == 200 and response.json()["papel"] == "membro"
    assert main(["listar-tokens"]) == 0
    listing = capsys.readouterr().out
    assert "robo | MCP" in listing and token not in listing
    with pytest.raises(SystemExit):
        main(["criar-token", "ninguem"])
