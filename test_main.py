import uuid

import pytest
from fastapi.testclient import TestClient

import database
from main import app
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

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

def test_requisicoes_simultaneas_criam_apenas_uma_ordem():
    headers = novo_header()

    def enviar(_):
        return client.post("/api/v1/orders", json=ORDER, headers=headers)

    with ThreadPoolExecutor(max_workers=10) as pool:
        respostas = list(pool.map(enviar, range(10)))

    codigos = [r.status_code for r in respostas]
    ids = {r.json()["id"] for r in respostas if r.status_code == 201}

    # só uma ordem foi realmente criada
    assert len(ids) == 1
    # todo mundo recebeu 201 (dono ou réplica) ou 409 (em andamento)
    assert set(codigos) <= {201, 409}

    with database.get_connection() as conn:
        total = conn.execute("SELECT COUNT(*) FROM idempotency_keys").fetchone()[0]
    assert total == 1

def test_erro_de_validacao_tem_formato_padrao():
    corpo = {**ORDER, "amount": -5}
    resp = client.post("/api/v1/orders", json=corpo, headers=novo_header())

    erro = resp.json()["error"]
    assert resp.status_code == 422
    assert erro["code"] == "VALIDATION_ERROR"
    assert erro["details"][0]["field"] == "amount"


def test_chave_reutilizada_tem_formato_padrao():
    headers = novo_header()
    client.post("/api/v1/orders", json=ORDER, headers=headers)

    resp = client.post(
        "/api/v1/orders", json={**ORDER, "amount": 200.00}, headers=headers
    )

    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"


def _envelhecer(key: str, **delta):
    """Muda o created_at da chave para o passado."""
    antigo = (datetime.now(timezone.utc) - timedelta(**delta)).isoformat()
    with database.get_connection() as conn:
        conn.execute(
            "UPDATE idempotency_keys SET created_at = ? WHERE key = ?",
            (antigo, key),
        )


def test_limpeza_apaga_chaves_antigas():
    headers = novo_header()
    client.post("/api/v1/orders", json=ORDER, headers=headers)
    _envelhecer(headers["Idempotency-Key"], hours=25)

    apagadas = database.delete_old_records(hours=24)

    assert apagadas == 1
    assert database.get_record(headers["Idempotency-Key"]) is None


def test_limpeza_preserva_chaves_recentes():
    headers = novo_header()
    client.post("/api/v1/orders", json=ORDER, headers=headers)

    assert database.delete_old_records(hours=24) == 0


def test_libera_chave_presa_em_processing():
    key = str(uuid.uuid4())
    database.reserve_key(key, "hash-qualquer")  # fica PROCESSING
    _envelhecer(key, seconds=60)

    assert database.release_stale_processing(seconds=30) == 1
    assert database.get_record(key) is None