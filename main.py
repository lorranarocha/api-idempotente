import asyncio
import hashlib
import json
import time
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import database


class APIError(Exception):
    """Erro de negócio com formato padronizado."""

    def __init__(self, status_code: int, code: str, message: str):
        self.status_code = status_code
        self.code = code
        self.message = message


async def cleanup_loop():
    """A cada 60 segundos, limpa chaves antigas e travadas."""
    while True:
        await asyncio.sleep(60)
        try:
            database.delete_old_records(hours=24)
            database.release_stale_processing(seconds=30)
        except Exception:
            pass  # a limpeza nunca pode derrubar a API


@asynccontextmanager
async def lifespan(app: FastAPI):
    database.init_db()
    task = asyncio.create_task(cleanup_loop())
    yield
    task.cancel()


app = FastAPI(title="API Idempotente", version="1.0.0", lifespan=lifespan)


def error_body(code: str, message: str, details: list | None = None) -> dict:
    error = {"code": code, "message": message}
    if details:
        error["details"] = details
    return {"error": error}


@app.exception_handler(APIError)
async def api_error_handler(request: Request, exc: APIError):
    return JSONResponse(
        status_code=exc.status_code,
        content=error_body(exc.code, exc.message),
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    details = [
        {
            "field": ".".join(str(p) for p in e["loc"] if p != "body"),
            "message": e["msg"],
        }
        for e in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content=error_body("VALIDATION_ERROR", "Dados inválidos", details),
    )


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content=error_body("INTERNAL_ERROR", "Erro interno do servidor"),
    )


class OrderIn(BaseModel):
    amount: float = Field(gt=0, description="Valor maior que zero")
    currency: str = Field(min_length=3, max_length=3)
    description: str | None = None

class OrderOut(BaseModel):
    id: UUID
    status: str
    amount: float
    currency: str
    description: str | None = None


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: list[dict] | None = None


class ErrorResponse(BaseModel):
    error: ErrorDetail    


def hash_body(body: OrderIn) -> str:
    raw = json.dumps(body.model_dump(), sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def process_order(body: OrderIn) -> dict:
    """Simula o trabalho real (ex: cobrar o cliente)."""
    time.sleep(0.2)
    return {"id": str(uuid4()), "status": "CREATED", **body.model_dump()}


@app.post(
    "/api/v1/orders",
    status_code=201,
    response_model=OrderOut,
    summary="Cria uma ordem de pagamento (idempotente)",
    description=(
        "Cria uma ordem. Reenviar a mesma `Idempotency-Key` com o mesmo corpo "
        "devolve a ordem original, sem criar outra (header "
        "`Idempotent-Replayed: true`)."
    ),
    responses={
        409: {
            "model": ErrorResponse,
            "description": "Requisição com a mesma chave ainda em andamento",
        },
        422: {
            "model": ErrorResponse,
            "description": "Dados inválidos ou chave reutilizada com outro corpo",
        },
        500: {"model": ErrorResponse, "description": "Erro interno"},
    },
)
def create_order(
    body: OrderIn,
    response: Response,
    idempotency_key: UUID = Header(
    ...,
    description="UUID único por operação. Reenvie o mesmo valor ao repetir a requisição.",
),
):
    key = str(idempotency_key)
    body_hash = hash_body(body)

    # 1. Tenta reservar a chave ANTES de processar
    if database.reserve_key(key, body_hash):
        try:
            order = process_order(body)
        except Exception:
            database.release_key(key)
            raise
        database.complete_key(key, order)
        return order

    # 2. A chave já existia
    saved = database.get_record(key)

    if saved is None:  # foi liberada no meio tempo
        raise APIError(409, "RETRY", "Tente novamente")

    if saved["hash"] != body_hash:
        raise APIError(
            422,
            "IDEMPOTENCY_KEY_REUSED",
            "Idempotency-Key já usada com outro corpo",
        )

    if saved["status"] == database.PROCESSING:
        raise APIError(
            409,
            "REQUEST_IN_PROGRESS",
            "Requisição em andamento, tente novamente",
        )

    response.headers["Idempotent-Replayed"] = "true"
    return saved["response"]