"""Aplicação FastAPI: uvicorn --factory servico.app:criar_app"""

import hmac
import json
import logging
import re
import sys
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)
from pydantic import BaseModel, Field, field_validator

from .chaves import resumir
from .config import Config
from .ia import Classificacao, ErroIA, ProvedorIA, Resumo, criar_provedor
from .limites import Limitador, criar_limitador

registro = logging.getLogger("servico")
LIMITE_CORPO = 200_000


class Entrada(BaseModel):
    texto: str = Field(min_length=1, max_length=20_000)

    @field_validator("texto")
    @classmethod
    def _nao_vazio(cls, valor: str) -> str:
        if not valor.strip():
            raise ValueError("o texto está vazio")
        return valor


class ErroAPI(Exception):
    def __init__(self, status: int, codigo: str, mensagem: str, cabecalhos: dict | None = None):
        super().__init__(mensagem)
        self.status, self.codigo, self.mensagem = status, codigo, mensagem
        self.cabecalhos = cabecalhos


def configurar_log() -> None:
    if not registro.handlers:
        saida = logging.StreamHandler(sys.stdout)
        saida.setFormatter(logging.Formatter("%(message)s"))
        registro.addHandler(saida)
        registro.setLevel(logging.INFO)
        registro.propagate = False


def registrar(evento: str, **campos) -> None:
    """Log em JSON. Nunca recebe o texto do usuário nem a chave."""
    registro.info(json.dumps({"evento": evento, **campos}, ensure_ascii=False))


class Metricas:
    def __init__(self):
        self.registro = CollectorRegistry()
        self.pedidos = Counter(
            "http_pedidos_total", "Pedidos", ["rota", "status"], registry=self.registro
        )
        self.duracao = Histogram(
            "http_duracao_segundos",
            "Duração",
            ["rota"],
            buckets=(0.05, 0.1, 0.5, 1, 2, 5, 10, 30, 60, 120),
            registry=self.registro,
        )
        self.tokens = Counter(
            "ia_tokens_total", "Tokens usados", ["cliente", "tipo"], registry=self.registro
        )


def _erro(request: Request, status: int, codigo: str, mensagem: str, cabecalhos=None):
    corpo = {"codigo": codigo, "mensagem": mensagem, "id": request.state.id}
    return JSONResponse({"erro": corpo}, status, headers=cabecalhos)


def criar_app(
    config: Config | None = None,
    provedor: ProvedorIA | None = None,
    limitador: Limitador | None = None,
) -> FastAPI:
    config = config or Config()
    provedor = provedor or criar_provedor(config)
    limitador = limitador or criar_limitador(config.limite_por_minuto, config.redis_url)
    metricas = Metricas()
    configurar_log()

    @asynccontextmanager
    async def ciclo(_: FastAPI):
        yield
        await provedor.fechar()
        await limitador.fechar()

    app = FastAPI(title="API de IA", version="1.0.0", lifespan=ciclo)
    portador = HTTPBearer(auto_error=False)

    @app.middleware("http")
    async def acompanhar(request: Request, proximo):
        recebido = request.headers.get("x-request-id", "")
        valido = re.fullmatch(r"[\w-]{1,64}", recebido)
        request.state.id = recebido if valido else uuid.uuid4().hex
        request.state.cliente = None
        inicio = time.perf_counter()
        try:
            tamanho = request.headers.get("content-length", "")
            if tamanho.isdigit() and int(tamanho) > LIMITE_CORPO:
                resposta = _erro(request, 413, "corpo_grande", "O pedido é grande demais.")
            else:
                resposta = await proximo(request)
        except Exception:
            registro.exception(json.dumps({"evento": "erro_interno", "id": request.state.id}))
            resposta = _erro(request, 500, "erro_interno", "Erro interno.")
        duracao = time.perf_counter() - inicio
        # Usa o modelo da rota, e não o endereço, para não criar métricas sem fim.
        rota = getattr(request.scope.get("route"), "path", "desconhecida")
        metricas.pedidos.labels(rota, resposta.status_code).inc()
        metricas.duracao.labels(rota).observe(duracao)
        registrar(
            "pedido",
            id=request.state.id,
            metodo=request.method,
            rota=rota,
            status=resposta.status_code,
            ms=round(duracao * 1000, 1),
            cliente=request.state.cliente,
        )
        resposta.headers["X-Request-ID"] = request.state.id
        return resposta

    @app.exception_handler(ErroAPI)
    async def _api(request: Request, erro: ErroAPI):
        return _erro(request, erro.status, erro.codigo, erro.mensagem, erro.cabecalhos)

    @app.exception_handler(ErroIA)
    async def _ia(request: Request, erro: ErroIA):
        causa = type(erro.__cause__).__name__ if erro.__cause__ else None
        registrar("erro_ia", id=request.state.id, codigo=erro.codigo, causa=causa)
        cabecalhos = {"Retry-After": "10"} if erro.status == 503 else None
        return _erro(request, erro.status, erro.codigo, erro.mensagem, cabecalhos)

    @app.exception_handler(RequestValidationError)
    async def _validacao(request: Request, erro: RequestValidationError):
        detalhes = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'][1:])}: {e['msg']}" for e in erro.errors()
        )
        return _erro(request, 422, "entrada_invalida", detalhes)

    async def autenticar(
        request: Request,
        credencial: Annotated[HTTPAuthorizationCredentials | None, Depends(portador)],
    ) -> str:
        resumo = resumir(credencial.credentials) if credencial else ""
        cliente = None
        # Percorre todas as chaves para o tempo não revelar qual delas quase bateu.
        for esperado, nome in config.clientes.items():
            if hmac.compare_digest(esperado, resumo):
                cliente = nome
        if cliente is None:
            raise ErroAPI(
                401, "nao_autorizado", "Chave ausente ou inválida.", {"WWW-Authenticate": "Bearer"}
            )
        request.state.cliente = cliente
        return cliente

    async def limitar(cliente: Annotated[str, Depends(autenticar)]) -> str:
        try:
            espera = await limitador.consumir(cliente)
        except Exception as erro:
            # Sem o contador não há como controlar o custo, então recusa.
            registrar("limitador_fora", causa=type(erro).__name__)
            raise ErroAPI(
                503, "indisponivel", "Serviço indisponível.", {"Retry-After": "10"}
            ) from erro
        if espera:
            raise ErroAPI(
                429,
                "limite_atingido",
                f"Limite de {config.limite_por_minuto} pedidos por minuto.",
                {"Retry-After": str(espera)},
            )
        return cliente

    async def gerar(cliente: str, instrucoes: str, texto: str, formato):
        saida, entrada, produzidos = await provedor.gerar(instrucoes, texto, formato)
        metricas.tokens.labels(cliente, "entrada").inc(entrada)
        metricas.tokens.labels(cliente, "saida").inc(produzidos)
        return saida

    Cliente = Annotated[str, Depends(limitar)]

    @app.post("/v1/resumos", response_model=Resumo, tags=["ia"])
    async def resumos(entrada: Entrada, cliente: Cliente):
        return await gerar(cliente, "Resuma o texto em português.", entrada.texto, Resumo)

    @app.post("/v1/classificacoes", response_model=Classificacao, tags=["ia"])
    async def classificacoes(entrada: Entrada, cliente: Cliente):
        instrucoes = "Classifique a mensagem de um cliente por sentimento e urgência."
        return await gerar(cliente, instrucoes, entrada.texto, Classificacao)

    @app.get("/saude", tags=["operacao"])
    async def saude():
        """O processo está de pé."""
        return {"status": "ok"}

    @app.get("/pronto", tags=["operacao"])
    async def pronto():
        """O serviço pode receber tráfego."""
        if not await limitador.pronto():
            raise ErroAPI(503, "indisponivel", "O Redis não respondeu.")
        return {"status": "pronto"}

    @app.get("/metrics", tags=["operacao"], dependencies=[Depends(autenticar)])
    async def metricas_prometheus():
        return Response(generate_latest(metricas.registro), media_type=CONTENT_TYPE_LATEST)

    return app
