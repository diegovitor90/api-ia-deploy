# Production-ready AI API

**English** · [Português](README.md)

A microservice that summarizes and classifies text with AI, with what a real service needs: authentication, rate limiting, monitoring and error handling. It responds in Portuguese or English.

```mermaid
flowchart LR
    C[Client] --> A[Authentication] --> L[Limit per client] --> I[AI model]
    L <--> R[(Redis)]
    A & L & I --> M[Metrics and logs]
```

## Routes

| Route | What it does | Key required |
| --- | --- | --- |
| `POST /v1/resumos` | Summary and key points | Yes |
| `POST /v1/classificacoes` | Sentiment and urgency | Yes |
| `GET /metrics` | Metrics in Prometheus format | Yes |
| `GET /saude` | The process is up | No |
| `GET /pronto` | Ready for traffic (checks Redis) | No |

Interactive documentation is at `/docs`.

## Getting started

Requires Python 3.11 or later.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m servico.chaves my-app     # copy the API_KEYS line into .env
uvicorn --factory servico.app:criar_app
```

```bash
curl http://localhost:8000/v1/classificacoes \
  -H "Authorization: Bearer YOUR_KEY" \
  -H "Accept-Language: en" \
  -H "Content-Type: application/json" \
  -d '{"texto": "My order has not arrived and I need it today!"}'
```

The language of the AI response and of the errors follows the `Accept-Language` header (`pt` or `en`; the default is Portuguese). Field names and codes, such as `limite_atingido` and `negativo`, never change, so your program can rely on them.

To test without spending credits, set `PROVEDOR=demonstracao` in `.env`. With Docker and Redis: `docker compose up --build`.

## Errors

Every error has the same format, with an `id` that also appears in the log:

```json
{"erro": {"codigo": "limite_atingido", "mensagem": "Limit of 30 requests per minute.", "id": "9f2c"}}
```

| Status | When |
| --- | --- |
| 401 | Missing or invalid key |
| 413, 422 | Request too large or invalid |
| 429 | Client limit reached, with `Retry-After` |
| 502, 503, 504 | The model failed, is busy or took too long |

## Design decisions

- **Keys stored as hashes:** if the configuration leaks, the keys do not leak with it.
- **Limit in Redis:** the count is shared by all instances. Without `REDIS_URL` it stays in memory and only works for a single instance.
- **Redis down means blocked:** without the count there is no cost control, so the service refuses requests.
- **Logs without content:** the submitted text and the keys are never logged.

## Deploying to Google Cloud Run

Store the secrets in Secret Manager, give the Cloud Run service account access to them and run:

```bash
gcloud run deploy api-ia --source . --region southamerica-east1 \
  --set-secrets OPENAI_API_KEY=openai-key:latest,API_KEYS=api-keys:latest \
  --max-instances 1 --allow-unauthenticated
```

`--allow-unauthenticated` opens the route at Google, and the API's own key is still required. To use more than one instance, set `REDIS_URL`. On AWS, the same image runs on ECS with Fargate.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

They need no internet and no key.

## Security

**Protected**

- **Access:** the AI routes and the metrics require a key, stored only as a hash, and the AI routes have a limit per client.
- **Input and output:** the text has a maximum size, and the model's answer must follow a fixed format.
- **Logs:** the submitted text and the keys do not appear in logs, and errors do not reveal internal details.
- **Docker:** the service runs as a user without administrator privileges.
- **Libraries:** every week GitHub checks for known flaws and opens an issue if it finds any.

**Remaining risk**

- **Prompt injection:** a text can try to change its own summary or classification. Do not use the result for automatic decisions without review.
- **HTTPS:** the API does not set it up by itself. Publish it behind a service that does, such as Cloud Run.
- **Data sent out:** the text goes to OpenAI.

## Limitations

- The limit uses a fixed one-minute window: a client can bunch requests around the turn of a window.
- The size limit relies on the `Content-Length` header. Keep a limit on the entry proxy as well.

## License

[MIT](LICENSE): you may use, modify and distribute the code as long as you keep the copyright notice.
