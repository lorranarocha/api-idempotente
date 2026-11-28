import json
import sqlite3
from datetime import datetime, timedelta, timezone

DB_PATH = "idempotency.db"

PROCESSING = "PROCESSING"
COMPLETED = "COMPLETED"


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS idempotency_keys (
                key        TEXT PRIMARY KEY,
                body_hash  TEXT NOT NULL,
                status     TEXT NOT NULL,
                response   TEXT,
                created_at TEXT NOT NULL
            )
            """
        )


def reserve_key(key: str, body_hash: str) -> bool:
    """
    Tenta reservar a chave com status PROCESSING.
    Retorna True se conseguiu (você é o dono do processamento),
    False se a chave já existia.
    """
    try:
        with get_connection() as conn:
            conn.execute(
                "INSERT INTO idempotency_keys "
                "(key, body_hash, status, response, created_at) "
                "VALUES (?, ?, ?, NULL, ?)",
                (
                    key,
                    body_hash,
                    PROCESSING,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        return True
    except sqlite3.IntegrityError:
        return False


def complete_key(key: str, response: dict) -> None:
    """Marca a chave como COMPLETED e guarda a resposta."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE idempotency_keys SET status = ?, response = ? WHERE key = ?",
            (COMPLETED, json.dumps(response), key),
        )


def release_key(key: str) -> None:
    """Libera a chave se o processamento falhou (permite nova tentativa)."""
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM idempotency_keys WHERE key = ? AND status = ?",
            (key, PROCESSING),
        )


def get_record(key: str) -> dict | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM idempotency_keys WHERE key = ?", (key,)
        ).fetchone()

    if row is None:
        return None

    return {
        "hash": row["body_hash"],
        "status": row["status"],
        "response": json.loads(row["response"]) if row["response"] else None,
    }


def delete_old_records(hours: int = 24) -> int:
    limite = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM idempotency_keys WHERE created_at < ?", (limite,)
        )
        return cursor.rowcount


def clear_all() -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM idempotency_keys")


def release_stale_processing(seconds: int = 30) -> int:
    """Libera chaves presas em PROCESSING há mais de X segundos."""
    limite = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
    with get_connection() as conn:
        cursor = conn.execute(
            "DELETE FROM idempotency_keys WHERE status = ? AND created_at < ?",
            (PROCESSING, limite),
        )
        return cursor.rowcount