# API Idempotente

API REST de ordens de pagamento que demonstra o conceito de **idempotência**: enviar a mesma requisição várias vezes produz o mesmo resultado que enviá-la uma única vez.

Desafio 0002 - API Idempotente. Feito por [Lorrana Rocha](https://github.com/lorranarocha).

## Por que idempotência?

Se o cliente clica em "pagar" e a conexão cai, o app tenta de novo. Sem idempotência, o cliente seria cobrado duas vezes. Aqui, o cliente envia um header `Idempotency-Key` único por operação, e o servidor garante que a ordem é criada **uma única vez**, mesmo com repetições ou requisições simultâneas.

## Tecnologias

- Python 3.10+
- FastAPI (API, validação e documentação OpenAPI)
- SQLite (persistência das chaves)
- pytest (testes)

## Como rodar

```bash
git clone https://github.com/lorranarocha/api-idempotente.git
cd api-idempotente
python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # Mac/Linux
pip install -r requirements.txt
uvicorn main:app --reload
```

- API: http://localhost:8000
- Documentação interativa (Swagger): http://localhost:8000/docs

## Como rodar os testes

```bash
pytest -v
```

Os testes usam um banco SQLite temporário, então não afetam o `idempotency.db` real.

## Exemplo de uso

```bash
curl -X POST http://localhost:8000/api/v1/orders \
  -H "Idempotency-Key: 550e8400-e29b-41d4-a716-446655440000" \
  -H "Content-Type: application/json" \
  -d '{"amount": 100.00, "currency": "BRL", "description": "Test order"}'
```

Resposta (`201 Created`):

```json
{
  "id": "c3d3ac94-dad0-4863-871c-655f05f19880",
  "status": "CREATED",
  "amount": 100.0,
  "currency": "BRL",
  "description": "Test order"
}
```

Repetindo a mesma requisição, a resposta é idêntica (mesmo `id`) e inclui o header `Idempotent-Replayed: true`.

> No PowerShell, use `curl.exe` em vez de `curl`, ou teste pelo Swagger.

## Endpoint

### `POST /api/v1/orders`

| Item | Descrição |
|---|---|
| Header `Idempotency-Key` | Obrigatório. UUID único por operação |
| Body `amount` | Obrigatório. Número maior que zero |
| Body `currency` | Obrigatório. Código da moeda com 3 letras (ex: `BRL`) |
| Body `description` | Opcional. Texto livre |

### Respostas

| Código | Quando acontece |
|---|---|
| `201` | Ordem criada, ou resposta salva devolvida (com `Idempotent-Replayed: true`) |
| `409` | Já existe uma requisição com a mesma chave em andamento. Tente novamente |
| `422` | Dados inválidos, chave ausente/inválida, ou chave reutilizada com outro corpo |
| `500` | Erro interno (sem detalhes internos expostos) |

Todos os erros seguem o mesmo formato:

```json
{
  "error": {
    "code": "IDEMPOTENCY_KEY_REUSED",
    "message": "Idempotency-Key já usada com outro corpo",
    "details": []
  }
}
```

Códigos usados: `VALIDATION_ERROR`, `IDEMPOTENCY_KEY_REUSED`, `REQUEST_IN_PROGRESS`, `RETRY`, `INTERNAL_ERROR`. O campo `details` só aparece em erros de validação, listando o campo e a mensagem.

## Como a idempotência funciona

1. O corpo da requisição gera um **hash SHA-256**.
2. A API tenta **reservar** a chave no banco com status `PROCESSING`, **antes** de processar.
3. Quem conseguiu reservar processa a ordem e grava a resposta com status `COMPLETED`.
4. Quem não conseguiu (chave já existe) olha o registro:
   - hash diferente: `422` (chave reutilizada com outro corpo)
   - ainda `PROCESSING`: `409` (em andamento)
   - `COMPLETED`: devolve a resposta salva, sem reprocessar

## Decisões de projeto

- **Reservar antes de processar.** Salvar apenas depois do processamento deixaria uma brecha: duas requisições simultâneas processariam as duas (e, num caso real, cobrariam duas vezes). Com a reserva, só uma processa.
- **Concorrência delegada ao banco.** A chave é `PRIMARY KEY`, então o `INSERT` é atômico: só uma requisição vence. Não há lock em memória, o que funciona mesmo com vários processos.
- **Hash do corpo.** Detecta o reuso indevido de uma chave com dados diferentes.
- **Liberação em caso de falha.** Se o processamento falha, a chave é removida para o cliente poder tentar de novo.
- **Limpeza automática.** Uma tarefa em segundo plano roda a cada 60 segundos e:
  - apaga chaves com mais de 24 horas;
  - libera chaves presas em `PROCESSING` há mais de 30 segundos (por exemplo, se o servidor caiu no meio do processamento).
- **Erros padronizados.** Handlers globais garantem um formato único e evitam vazar detalhes internos.

## Testes

Cobrem: criação com chave nova, repetição com mesmo corpo, repetição com corpo diferente, chaves distintas, validação de entrada, header ausente, **10 requisições simultâneas com a mesma chave (só 1 ordem criada)**, formato dos erros e rotinas de limpeza.

## Limitações e evolução futura

- **SQLite** atende bem ao desafio, mas escreve em um arquivo local. Para vários servidores, o ideal é PostgreSQL ou Redis (com `SET NX` e TTL nativo).
- A limpeza roda dentro do processo da API. Com várias instâncias, o mais indicado é um job agendado separado (cron) ou TTL nativo do banco.
- O processamento da ordem é simulado (`time.sleep`). Numa aplicação real, ele chamaria um gateway de pagamento, que também deveria receber uma chave de idempotência.
- Se a chave for `PROCESSING` e o servidor cair, o cliente só consegue tentar de novo após o tempo de liberação (30 s).
- Ideias futuras: endpoint `GET /api/v1/orders/{id}`, autenticação, métricas e logs estruturados.