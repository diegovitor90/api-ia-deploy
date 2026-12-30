"""Testes sem rede e sem chave."""

import asyncio
import json
import logging
import sys
from types import SimpleNamespace

import fakeredis
import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from servico.app import criar_app
from servico.chaves import resumir
from servico.config import Config
from servico.ia import ErroIA, ProvedorDemonstracao, ProvedorOpenAI, Resumo
from servico.idiomas import TEXTOS, escolher
from servico.limites import LimitadorMemoria, LimitadorRedis

ACESSO = {"Authorization": "Bearer chave-da-ana"}
TEXTO = {"texto": "O pedido atrasou."}


def config(**extra) -> Config:
    chaves = f"ana:{resumir('chave-da-ana')},bia:{resumir('chave-da-bia')}"
    return Config(_env_file=None, api_keys=chaves, provedor="demonstracao", **extra)


def cliente(provedor=None, limitador=None, **extra) -> TestClient:
    app = criar_app(config(**extra), provedor or ProvedorDemonstracao(), limitador)
    return TestClient(app, raise_server_exceptions=False)


class Quebrado(ProvedorDemonstracao):
    def __init__(self, erro):
        self.erro = erro

    async def gerar(self, *_):
        raise self.erro


def test_resumo_e_classificacao():
    c = cliente()
    assert c.post("/v1/resumos", json=TEXTO, headers=ACESSO).json()["pontos_principais"]
    resposta = c.post("/v1/classificacoes", json=TEXTO, headers=ACESSO)
    assert resposta.json()["sentimento"] == "neutro"


@pytest.mark.parametrize("cabecalhos", [{}, {"Authorization": "Bearer errada"}])
@pytest.mark.parametrize(("metodo", "rota"), [("POST", "/v1/resumos"), ("GET", "/metrics")])
def test_exige_chave(metodo, rota, cabecalhos):
    resposta = cliente().request(metodo, rota, json=TEXTO, headers=cabecalhos)
    assert resposta.status_code == 401
    assert resposta.json()["erro"]["codigo"] == "nao_autorizado"


def test_limite_e_separado_por_cliente():
    c = cliente(limite_por_minuto=2, limitador=LimitadorMemoria(2, lambda: 90.0))
    codigos = [c.post("/v1/resumos", json=TEXTO, headers=ACESSO).status_code for _ in range(3)]
    assert codigos == [200, 200, 429]
    ultima = c.post("/v1/resumos", json=TEXTO, headers=ACESSO)
    assert ultima.headers["retry-after"] == "30"
    outra = {"Authorization": "Bearer chave-da-bia"}
    assert c.post("/v1/resumos", json=TEXTO, headers=outra).status_code == 200


@pytest.mark.parametrize("tipo", ["memoria", "redis"])
def test_limite_renova_na_janela_seguinte(tipo):
    async def rodar():
        agora = [0.0]
        if tipo == "redis":
            limitador = LimitadorRedis(1, fakeredis.FakeAsyncRedis(), lambda: agora[0])
        else:
            limitador = LimitadorMemoria(1, lambda: agora[0])
        assert await limitador.consumir("ana") == 0
        assert await limitador.consumir("ana") == 60
        agora[0] = 60.0
        assert await limitador.consumir("ana") == 0
        assert await limitador.pronto()

    asyncio.run(rodar())


def test_limitador_fora_do_ar_recusa():
    class Fora(LimitadorMemoria):
        async def consumir(self, cliente):
            raise ConnectionError

        async def pronto(self):
            return False

    c = cliente(limitador=Fora(1))
    assert c.post("/v1/resumos", json=TEXTO, headers=ACESSO).status_code == 503
    assert c.get("/pronto").status_code == 503
    assert c.get("/saude").status_code == 200


@pytest.mark.parametrize("corpo", [{}, {"texto": "  "}, {"texto": "x" * 20_001}])
def test_entrada_invalida(corpo):
    resposta = cliente().post("/v1/resumos", json=corpo, headers=ACESSO)
    assert resposta.status_code == 422
    assert resposta.json()["erro"]["id"] == resposta.headers["x-request-id"]


def test_corpo_grande():
    resposta = cliente().post("/v1/resumos", content=b"x" * 200_001, headers=ACESSO)
    assert resposta.status_code == 413


def test_erro_da_ia_e_erro_interno():
    ocupada = cliente(Quebrado(ErroIA(503, "ia_ocupada")))
    resposta = ocupada.post("/v1/resumos", json=TEXTO, headers=ACESSO)
    assert resposta.status_code == 503 and resposta.headers["retry-after"] == "10"
    interno = cliente(Quebrado(RuntimeError("segredo")))
    resposta = interno.post("/v1/resumos", json=TEXTO, headers=ACESSO)
    assert resposta.status_code == 500
    assert "segredo" not in resposta.text
    assert resposta.json()["erro"]["id"]


PEDIDO = httpx.Request("POST", "https://api.openai.com/v1/responses")


@pytest.mark.parametrize(
    ("falha", "status"),
    [
        (openai.APITimeoutError(PEDIDO), 504),
        (openai.APIConnectionError(request=PEDIDO), 502),
        (openai.RateLimitError("x", response=httpx.Response(429, request=PEDIDO), body=None), 503),
        (None, 502),
    ],
)
def test_traduz_erros_da_openai(falha, status):
    async def parse(**_):
        if falha:
            raise falha
        return SimpleNamespace(output_parsed=None, usage=None)

    falso = SimpleNamespace(responses=SimpleNamespace(parse=parse))
    with pytest.raises(ErroIA) as erro:
        asyncio.run(ProvedorOpenAI(config(), falso).gerar("resumir", "t", Resumo, "pt"))
    assert erro.value.status == status


def test_metricas_e_log_sem_dados_do_usuario(capsys, monkeypatch):
    c = cliente()
    # O log guarda o sys.stdout de quando foi configurado; aqui ele precisa ser o capturado.
    monkeypatch.setattr(logging.getLogger("servico").handlers[0], "stream", sys.stdout)
    c.post("/v1/resumos", json=TEXTO, headers={**ACESSO, "X-Request-ID": "abc-1"})
    c.get("/rota/inexistente")
    metricas = c.get("/metrics", headers=ACESSO).text
    assert 'http_pedidos_total{rota="/v1/resumos",status="200"} 1.0' in metricas
    assert "inexistente" not in metricas
    saida = capsys.readouterr().out
    linha = json.loads(saida.splitlines()[0])
    assert linha["id"] == "abc-1" and linha["cliente"] == "ana"
    assert "atrasou" not in saida and "chave-da-ana" not in saida


def test_configuracao_recusa_chave_em_texto_puro():
    with pytest.raises(ValidationError):
        Config(_env_file=None, api_keys="ana:chave-em-texto")


@pytest.mark.parametrize(
    ("cabecalho", "idioma"),
    [
        (None, "pt"),
        ("en-US,en;q=0.9,pt;q=0.8", "en"),
        ("pt;q=0.5, en;q=0.9", "en"),
        ("fr, en;q=0", "pt"),
        ("en;q=lixo", "pt"),
        ("*", "pt"),
    ],
)
def test_escolha_de_idioma(cabecalho, idioma):
    assert escolher(cabecalho) == idioma


def test_idiomas_tem_os_mesmos_textos():
    assert TEXTOS["pt"].keys() == TEXTOS["en"].keys()


def test_respostas_e_erros_em_ingles():
    ingles = {**ACESSO, "Accept-Language": "en-US"}
    c = cliente(limitador=LimitadorMemoria(3, lambda: 0.0), limite_por_minuto=3)
    certa = c.post("/v1/resumos", json=TEXTO, headers=ingles)
    assert certa.json()["resumo"].startswith("[demo]")
    assert certa.headers["content-language"] == "en"

    def mensagem(**pedido):
        cabecalhos = {**ingles, "Content-Type": "application/json"}
        resposta = c.post("/v1/resumos", headers=cabecalhos, **pedido)
        return resposta.json()["erro"]["mensagem"]

    assert mensagem(json={}) == "texto: required field"
    assert mensagem(json={"texto": " "}) == "texto: the text is empty"
    assert mensagem(content=b"{") == "invalid JSON"
    assert mensagem(json=TEXTO) == "Limit of 3 requests per minute."
    assert c.get("/nada", headers=ingles).json()["erro"]["mensagem"] == "Route not found."
    assert c.get("/metrics", headers={"Accept-Language": "en"}).json()["erro"]["mensagem"] == (
        "Missing or invalid key."
    )


def test_erro_de_validacao_em_portugues():
    longa = cliente().post("/v1/resumos", json={"texto": "x" * 20_001}, headers=ACESSO)
    assert longa.json()["erro"]["mensagem"] == "texto: passa de 20000 caracteres"
