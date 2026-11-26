import json
import sqlite3
from datetime import datetime, timedelta, timezone

DB_PATH = "idempotency.db"


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # permite acessar colunas pelo nome
    return conn


def init_db() -> None:
    """Cria a tabela se ela ainda não existir."""
    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS idempotency_keys (
                key        TEXT PRIMARY KEY,
                body_hash  TEXT NOT NULL,
                response   TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )


def get_record(key: str) -> dict | None:
    """Busca uma chave. Retorna None se ela nunca foi usada."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM idempotency_keys WHERE key = ?", (key,)
        ).fetchone()

    if row is None:
        return None

    return {
        "hash": row["body_hash"],
        "response": json.loads(row["response"]),
    }


def save_record(key: str, body_hash: str, response: dict) -> bool:
    """
    Salva uma chave nova.
    Retorna True se salvou, False se a chave já existia
    (o banco recusa duplicatas por causa da PRIMARY KEY).
    """
    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO idempotency_keys VALUES (?, ?, ?, ?)",
                (
                    key,
                    body_hash,
                    json.dumps(response),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        return True
    except sqlite3.IntegrityError:
        return False


def delete_old_records(hours: int = 24) -> int:
    """Apaga chaves mais antigas que X horas. Retorna quantas apagou."""
    limite = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM idempotency_keys WHERE created_at < ?", (limite,)
        )
        return cursor.rowcount


def clear_all() -> None:
    """Esvazia a tabela (útil nos testes)."""
    with get_connection() as conn:
        conn.execute("DELETE FROM idempotency_keys")