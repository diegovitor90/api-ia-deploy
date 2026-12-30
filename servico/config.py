"""Configuração por variáveis de ambiente."""

import re
from functools import cached_property
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Formato: "cliente:hash_sha256,outro:hash_sha256". Gere com python -m servico.chaves
    api_keys: str
    provedor: Literal["openai", "demonstracao"] = "openai"
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-6-luna"
    tempo_limite: float = 30
    limite_por_minuto: int = 30
    redis_url: str | None = None

    @field_validator("api_keys")
    @classmethod
    def _conferir(cls, valor: str) -> str:
        itens = [item.strip() for item in valor.split(",") if item.strip()]
        if not itens:
            raise ValueError("defina ao menos uma chave em API_KEYS")
        for item in itens:
            if not re.fullmatch(r"[\w-]{1,40}:[0-9a-f]{64}", item):
                raise ValueError("use o formato cliente:hash_sha256 em API_KEYS")
        return ",".join(itens)

    @cached_property
    def clientes(self) -> dict[str, str]:
        """Mapa de hash para nome do cliente."""
        pares = (item.split(":") for item in self.api_keys.split(","))
        return {resumo: nome for nome, resumo in pares}
