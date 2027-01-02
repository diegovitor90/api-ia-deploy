# API de IA pronta para produção

[English](README.en.md) · **Português**

Microsserviço que resume e classifica textos com IA, com o que um serviço real precisa: autenticação, limite de uso, monitoramento e tratamento de erros.

```mermaid
flowchart LR
    C[Cliente] --> A[Autenticação] --> L[Limite por cliente] --> I[Modelo de IA]
    L <--> R[(Redis)]
    A & L & I --> M[Métricas e logs]
```

## Rotas

| Rota | O que faz | Exige chave |
| --- | --- | --- |
| `POST /v1/resumos` | Resumo e pontos principais | Sim |
| `POST /v1/classificacoes` | Sentimento e urgência | Sim |
| `GET /metrics` | Métricas no formato Prometheus | Sim |
| `GET /saude` | O processo está de pé | Não |
| `GET /pronto` | Pode receber tráfego (confere o Redis) | Não |

A documentação interativa fica em `/docs`.

## Como rodar

Requer Python 3.11 ou mais novo.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m servico.chaves meu-app     # copie a linha API_KEYS para o .env
uvicorn --factory servico.app:criar_app
```

```bash
curl http://localhost:8000/v1/classificacoes \
  -H "Authorization: Bearer SUA_CHAVE" \
  -H "Content-Type: application/json" \
  -d '{"texto": "Meu pedido não chegou e preciso dele hoje!"}'
```

O idioma da resposta da IA e dos erros segue o cabeçalho `Accept-Language` (`pt` ou `en`; o padrão é português). Os nomes dos campos e os códigos, como `limite_atingido` e `negativo`, não mudam, para o seu programa poder confiar neles.

Para testar sem gastar créditos, use `PROVEDOR=demonstracao` no `.env`. Com Docker e Redis: `docker compose up --build`.

## Erros

Todo erro tem o mesmo formato, com um `id` que aparece também no log:

```json
{"erro": {"codigo": "limite_atingido", "mensagem": "Limite de 30 pedidos por minuto.", "id": "9f2c"}}
```

| Status | Quando |
| --- | --- |
| 401 | Chave ausente ou inválida |
| 413, 422 | Pedido grande demais ou inválido |
| 429 | Limite do cliente, com `Retry-After` |
| 502, 503, 504 | O modelo falhou, está ocupado ou demorou |

## Decisões de projeto

- **Chaves guardadas como hash:** se a configuração vazar, as chaves não vazam junto.
- **Limite no Redis:** a contagem vale para todas as instâncias. Sem `REDIS_URL`, ela fica na memória e só serve para uma instância.
- **Redis fora do ar bloqueia:** sem a contagem não há controle de custo, então o serviço recusa os pedidos.
- **Logs sem conteúdo:** o texto enviado e as chaves nunca são registrados.

## Publicar no Google Cloud Run

Guarde os segredos no Secret Manager, dê à conta de serviço do Cloud Run acesso a eles e rode:

```bash
gcloud run deploy api-ia --source . --region southamerica-east1 \
  --set-secrets OPENAI_API_KEY=openai-key:latest,API_KEYS=api-keys:latest \
  --max-instances 1 --allow-unauthenticated
```

`--allow-unauthenticated` libera a rota no Google, e a chave da própria API continua obrigatória. Para usar mais de uma instância, configure `REDIS_URL`. Na AWS, a mesma imagem roda no ECS com Fargate.

## Testes

```bash
pip install -r requirements-dev.txt
pytest
```

Rodam sem internet e sem chave.

## Segurança

**Protegido**

- **Acesso:** as rotas de IA e as métricas exigem chave, guardada só como hash, e as rotas de IA têm limite por cliente.
- **Entrada e saída:** o texto tem tamanho máximo, e a resposta do modelo precisa seguir um formato fixo.
- **Registros:** o texto enviado e as chaves não aparecem nos logs, e os erros não revelam detalhes internos.
- **Docker:** o serviço roda com um usuário sem privilégios de administrador.
- **Bibliotecas:** toda semana o GitHub procura falhas conhecidas e abre uma issue se achar alguma.

**Risco que continua**

- **Prompt injection:** um texto pode tentar mudar o próprio resumo ou a própria classificação. Não use o resultado para decisões automáticas sem conferência.
- **HTTPS:** a API não o configura sozinha. Publique-a atrás de um serviço que faça isso, como o Cloud Run.
- **Dados enviados:** o texto vai para a OpenAI.

## Limitações

- A janela do limite é fixa por minuto: um cliente pode concentrar pedidos na virada de uma janela para outra.
- O limite de tamanho usa o cabeçalho `Content-Length`. Mantenha também um limite no proxy de entrada.

## Licença

[MIT](LICENSE): você pode usar, modificar e distribuir o código, desde que mantenha o aviso de autoria.
