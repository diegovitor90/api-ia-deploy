"""Acesso ao modelo, com erros traduzidos para os do serviço."""

from dataclasses import dataclass
from typing import Literal, Protocol, TypeVar

import openai
from pydantic import BaseModel, Field

from .config import Config
from .idiomas import Idioma, traduzir


class Resumo(BaseModel):
    resumo: str = Field(description="Resumo fiel ao texto")
    pontos_principais: list[str] = Field(description="De 1 a 5 pontos principais")


class Classificacao(BaseModel):
    sentimento: Literal["positivo", "neutro", "negativo"]
    urgente: bool
    motivo: str = Field(description="Justificativa em uma frase")


Saida = TypeVar("Saida", bound=BaseModel)


@dataclass
class ErroIA(Exception):
    status: int
    codigo: str  # chave do texto em idiomas.py


class ProvedorIA(Protocol):
    async def gerar(
        self, tarefa: str, texto: str, formato: type[Saida], idioma: Idioma
    ) -> tuple[Saida, int, int]:
        """Devolve a saída e os tokens de entrada e de saída."""

    async def fechar(self) -> None: ...


class ProvedorOpenAI:
    def __init__(self, config: Config, cliente=None):
        if cliente is None:
            if not config.openai_api_key:
                raise RuntimeError("Defina OPENAI_API_KEY ou use PROVEDOR=demonstracao.")
            cliente = openai.AsyncOpenAI(
                api_key=config.openai_api_key.get_secret_value(),
                timeout=config.tempo_limite,
                max_retries=2,  # novas tentativas com espera crescente, feitas pelo SDK
            )
        self._cliente, self._modelo = cliente, config.openai_model

    async def gerar(self, tarefa, texto, formato, idioma):
        try:
            resposta = await self._cliente.responses.parse(
                model=self._modelo,
                instructions=f"{traduzir(idioma, tarefa)} {traduzir(idioma, 'dado')}",
                input=texto,
                text_format=formato,
                store=False,
            )
        except openai.APITimeoutError as erro:
            raise ErroIA(504, "ia_demorou") from erro
        except openai.RateLimitError as erro:
            raise ErroIA(503, "ia_ocupada") from erro
        except openai.APIError as erro:
            raise ErroIA(502, "ia_falhou") from erro
        except ValueError as erro:
            raise ErroIA(502, "ia_formato") from erro
        if resposta.output_parsed is None:
            raise ErroIA(502, "ia_sem_resposta")
        uso = resposta.usage
        return (
            resposta.output_parsed,
            uso.input_tokens if uso else 0,
            uso.output_tokens if uso else 0,
        )

    async def fechar(self) -> None:
        await self._cliente.close()


class ProvedorDemonstracao:
    """Respostas fixas, para testar a API sem chave e sem custo."""

    async def gerar(self, tarefa, texto, formato, idioma):
        marca = traduzir(idioma, "demo")
        if formato is Resumo:
            pontos = [traduzir(idioma, "exemplo")]
            dados = {"resumo": f"{marca} {texto[:120]}", "pontos_principais": pontos}
        else:
            dados = {"sentimento": "neutro", "urgente": False, "motivo": marca}
        return formato(**dados), 0, 0

    async def fechar(self) -> None:
        pass


def criar_provedor(config: Config) -> ProvedorIA:
    return ProvedorOpenAI(config) if config.provedor == "openai" else ProvedorDemonstracao()
