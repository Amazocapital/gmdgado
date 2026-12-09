from concurrent.futures import ThreadPoolExecutor

import pytest

from server.db import connect, now_ms
from server.sync import COLLECTIONS


def change(record_id="lote1", data=None, ts=100, col="lotes"):
    return {"col": col, "id": record_id, "data": {"id": record_id, "nome": "Lote"} if data is None else data, "ts": ts}


def sync(client, headers, changes=None, since=0):
    response = client.post("/api/sync", headers=headers, json={"since": since, "changes": changes or []})
    assert response.status_code == 200, response.text
    body = response.json()
    # o papel do usuário acompanha toda resposta; os testes de papéis ficam em test_roles.py
    assert body.pop("papel") in ("dono", "membro", "tratador", "consulta")
    return body


def test_first_push_pull_and_tombstone(client, headers, member):
    pushed = sync(client, headers, [change()])
    assert pushed == {"rev": 1, "changes": [], "more": False}
    other_headers = {"Authorization": "Bearer " + member["token"]}
    pulled = sync(client, other_headers)
    assert pulled["changes"] == [dict(change(), rev=1, by="Dona Ana")]
    deleted = dict(change(ts=101), data=None)
    assert sync(client, other_headers, [deleted], since=1)["rev"] == 2
    assert sync(client, headers, since=1)["changes"] == [dict(deleted, rev=2, by="Beto")]
    assert client.get("/api/export", headers=headers).json()["cols"]["lotes"] == []


def test_lww_winner_returned_even_before_since(client, headers):
    sync(client, headers, [change(ts=200)])
    newer = change(data={"nome": "Mais novo"}, ts=300)
    assert sync(client, headers, [newer], since=1)["rev"] == 2
    result = sync(client, headers, [change(ts=250)], since=2)
    assert result == {"rev": 2, "changes": [dict(newer, rev=2, by="Dona Ana")], "more": False}
    tied = change(data={"nome": "Empate diferente"}, ts=300)
    assert sync(client, headers, [tied], since=2)["rev"] == 3
    assert sync(client, headers)["changes"][0]["data"] == tied["data"]


def test_idempotent_canonical_json_and_tombstone(client, headers):
    first = change(data={"a": 1, "b": {"x": 2, "y": 3}})
    sync(client, headers, [first])
    repeat = change(data={"b": {"y": 3, "x": 2}, "a": 1})
    result = sync(client, headers, [repeat], since=1)
    assert result == {"rev": 1, "changes": [], "more": False}
    deleted = dict(change(ts=101), data=None)
    assert sync(client, headers, [deleted], since=1)["rev"] == 2
    assert sync(client, headers, [deleted], since=2)["rev"] == 2


def test_future_timestamp_clamped(client, headers, monkeypatch, database):
    monkeypatch.setattr("server.sync.now_ms", lambda: 1_000_000)
    sync(client, headers, [change(ts=9_000_000_000)])
    result = sync(client, headers)
    assert result["changes"][0]["ts"] == 1_300_000
    with connect(database) as conn:
        row = conn.execute("SELECT ts, updated_at FROM records").fetchone()
        assert row["ts"] == 1_300_000
        assert row["updated_at"] == 1_000_000


@pytest.mark.parametrize("invalid", [
    dict(change(), col="usuarios"), dict(change(), col=[]), dict(change(), id="../x"),
    dict(change(), id=""), dict(change(), id="x" * 65), dict(change(), data=[]),
    dict(change(), data="texto"), dict(change(), data={"valor": "ç" * 9000}),
    dict(change(), ts=True), dict(change(), ts=1.5), dict(change(), ts=2**63),
    dict(change(), col="cfg", id="outro"), {"col": "lotes", "id": "x", "ts": 1},
])
def test_invalid_change_rolls_back_whole_request(client, headers, database, invalid):
    response = client.post("/api/sync", headers=headers, json={"since": 0, "changes": [change(), invalid]})
    assert response.status_code == 400
    assert set(response.json()) == {"erro"}
    assert sync(client, headers) == {"rev": 0, "changes": [], "more": False}
    with connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM records").fetchone()[0] == 0


@pytest.mark.parametrize("body", [
    {"since": -1, "changes": []}, {"since": True, "changes": []}, {"since": 0.5, "changes": []},
    {"since": 2**63, "changes": []}, {"since": 0, "changes": {}},
    {"since": 0, "changes": [change()] * 2001}, {"since": 0, "changes": [1]},
])
def test_invalid_sync_envelope(client, headers, body):
    assert client.post("/api/sync", headers=headers, json=body).status_code == 400


def test_pagination_and_exclusion_of_accepted(client, headers):
    sync(client, headers, [change("r%d" % i) for i in range(2000)])
    sync(client, headers, [change("r%d" % i) for i in range(2000, 3010)])
    # Atualiza registro ainda não lido e adiciona outro: ambos excluídos da parte A.
    first = sync(client, headers, [change("r1", ts=200), change("new", ts=200)])
    assert first["more"] is True
    assert len(first["changes"]) == 3000
    assert first["rev"] == first["changes"][-1]["rev"]
    assert "r1" not in {item["id"] for item in first["changes"]}
    assert "new" not in {item["id"] for item in first["changes"]}
    second = sync(client, headers, since=first["rev"])
    assert second["more"] is False
    assert second["rev"] == 3012
    assert len(second["changes"]) == 11
    assert not ({item["id"] for item in first["changes"]} & {item["id"] for item in second["changes"]})
    assert [item["rev"] for item in first["changes"]] == sorted(item["rev"] for item in first["changes"])


def test_rejected_winners_added_beyond_page(client, headers):
    sync(client, headers, [change("r%d" % i, ts=200) for i in range(2000)])
    sync(client, headers, [change("r%d" % i, ts=200) for i in range(2000, 3002)])
    result = sync(client, headers, [change("r3001", ts=100)])
    assert result["more"] is True
    assert result["rev"] == 3000
    assert len(result["changes"]) == 3001
    assert result["changes"][-1]["id"] == "r3001"
    assert result["changes"][-1]["ts"] == 200


def test_duplicate_ids_return_final_winner_once(client, headers):
    result = sync(client, headers, [change(ts=300), change(ts=100), change(data={"final": True}, ts=400)])
    assert result["rev"] == 2
    assert len(result["changes"]) == 1
    assert result["changes"][0]["data"] == {"final": True}
    assert result["changes"][0]["ts"] == 400


def test_farm_isolation_and_export(client, headers, other_farm):
    sync(client, headers, [change(), change("cfg", {"diaria": 2}, col="cfg")])
    other_headers = {"Authorization": "Bearer " + other_farm["token"]}
    assert sync(client, other_headers) == {"rev": 0, "changes": [], "more": False}
    sync(client, other_headers, [change(data={"outra": True}, ts=500)])
    assert sync(client, headers)["rev"] == 2
    result = client.get("/api/export", headers=headers).json()
    assert result["rev"] == 2
    assert set(result["cols"]) == set(COLLECTIONS)
    assert result["cols"]["lotes"] == [change()["data"]]
    assert result["cols"]["cfg"] == [{"diaria": 2}]
    assert client.get("/api/export", headers=other_headers).json()["cols"]["lotes"] == [{"outra": True}]


def test_concurrent_sync_unique_monotonic_revisions(client, headers):
    def push(i):
        return sync(client, headers, [change("r%d" % i, ts=now_ms())])["rev"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        revisions = list(pool.map(push, range(24)))
    assert sorted(revisions) == list(range(1, 25))
    result = sync(client, headers)
    assert result["rev"] == 24
    assert len(result["changes"]) == 24
    assert [item["rev"] for item in result["changes"]] == list(range(1, 25))
