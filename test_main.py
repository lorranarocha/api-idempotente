import uuid

import pytest
from fastapi.testclient import TestClient

import database
from main import app

client = TestClient(app)

ORDER = {"amount": 100.00, "currency": "BRL", "description": "Test order"}


@pytest.fixture(autouse=True)
def banco_de_teste(tmp_path, monkeypatch):
    """Usa um banco temporário e vazio em cada teste."""
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test.db"))
    database.init_db()


def novo_header():
    return {"Idempotency-Key": str(uuid.uuid4())}


def test_cria_ordem_com_chave_nova():
    resp = client.post("/api/v1/orders", json=ORDER, headers=novo_header())

    assert resp.status_code == 201
    assert resp.json()["status"] == "CREATED"
    assert "idempotent-replayed" not in resp.headers


def test_mesma_chave_e_mesmo_corpo_retorna_mesma_ordem():
    headers = novo_header()

    primeira = client.post("/api/v1/orders", json=ORDER, headers=headers)
    segunda = client.post("/api/v1/orders", json=ORDER, headers=headers)

    assert primeira.status_code == 201
    assert segunda.status_code == 201
    assert primeira.json()["id"] == segunda.json()["id"]
    assert segunda.headers["idempotent-replayed"] == "true"
        # só uma ordem foi criada no banco
    with database.get_connection() as conn:
        total = conn.execute("SELECT COUNT(*) FROM idempotency_keys").fetchone()[0]
    assert total == 1


def test_mesma_chave_com_corpo_diferente_retorna_422():
    headers = novo_header()
    client.post("/api/v1/orders", json=ORDER, headers=headers)

    outro_corpo = {**ORDER, "amount": 200.00}
    resp = client.post("/api/v1/orders", json=outro_corpo, headers=headers)

    assert resp.status_code == 422


def test_chaves_diferentes_criam_ordens_diferentes():
    a = client.post("/api/v1/orders", json=ORDER, headers=novo_header())
    b = client.post("/api/v1/orders", json=ORDER, headers=novo_header())

    assert a.json()["id"] != b.json()["id"]


def test_valor_invalido_retorna_422():
    corpo = {**ORDER, "amount": -5}
    resp = client.post("/api/v1/orders", json=corpo, headers=novo_header())

    assert resp.status_code == 422


def test_sem_idempotency_key_retorna_422():
    resp = client.post("/api/v1/orders", json=ORDER)

    assert resp.status_code == 422