import hashlib
import json
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field

import database


@asynccontextmanager
async def lifespan(app: FastAPI):
    database.init_db()  # cria a tabela ao iniciar a API
    yield


app = FastAPI(title="API Idempotente", version="1.0.0", lifespan=lifespan)


class OrderIn(BaseModel):
    amount: float = Field(gt=0, description="Valor maior que zero")
    currency: str = Field(min_length=3, max_length=3)
    description: str | None = None


def hash_body(body: OrderIn) -> str:
    raw = json.dumps(body.model_dump(), sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


@app.post("/api/v1/orders", status_code=201)
def create_order(
    body: OrderIn,
    response: Response,
    idempotency_key: UUID = Header(...),
):
    key = str(idempotency_key)
    body_hash = hash_body(body)

    # Chave já vista: devolve o resultado salvo
    saved = database.get_record(key)
    if saved:
        if saved["hash"] != body_hash:
            raise HTTPException(
                status_code=422,
                detail="Idempotency-Key já usada com outro corpo",
            )
        response.headers["Idempotent-Replayed"] = "true"
        return saved["response"]

    # Chave nova: cria a ordem e tenta salvar
    order = {"id": str(uuid4()), "status": "CREATED", **body.model_dump()}

    if not database.save_record(key, body_hash, order):
        # Outra requisição salvou a mesma chave no meio tempo
        saved = database.get_record(key)
        if saved["hash"] != body_hash:
            raise HTTPException(
                status_code=422,
                detail="Idempotency-Key já usada com outro corpo",
            )
        response.headers["Idempotent-Replayed"] = "true"
        return saved["response"]

    return order