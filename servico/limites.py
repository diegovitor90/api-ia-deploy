"""Limite de requisições por cliente, em janelas de um minuto."""

import math
import time
from typing import Protocol

JANELA = 60


class Limitador(Protocol):
    async def consumir(self, cliente: str) -> int:
        """Conta uma requisição. Devolve 0 se liberada ou os segundos de espera."""

    async def pronto(self) -> bool: ...
    async def fechar(self) -> None: ...


def _janela(agora: float) -> tuple[int, int]:
    numero = int(agora // JANELA)
    return numero, max(1, math.ceil((numero + 1) * JANELA - agora))


class LimitadorMemoria:
    """Para uma única instância. Com várias, use o Redis."""

    def __init__(self, limite: int, relogio=time.time):
        self._limite, self._relogio = limite, relogio
        self._contagens: dict[str, tuple[int, int]] = {}

    async def consumir(self, cliente: str) -> int:
        janela, espera = _janela(self._relogio())
        anterior, total = self._contagens.get(cliente, (janela, 0))
        total = total + 1 if anterior == janela else 1
        self._contagens[cliente] = (janela, total)
        return 0 if total <= self._limite else espera

    async def pronto(self) -> bool:
        return True

    async def fechar(self) -> None:
        pass


class LimitadorRedis:
    """Contagem compartilhada entre todas as instâncias."""

    def __init__(self, limite: int, cliente, relogio=time.time):
        self._limite, self._redis, self._relogio = limite, cliente, relogio

    async def consumir(self, cliente: str) -> int:
        janela, espera = _janela(self._relogio())
        chave = f"limite:{cliente}:{janela}"
        async with self._redis.pipeline(transaction=True) as lote:
            lote.incr(chave)
            lote.expire(chave, JANELA * 2)
            total, _ = await lote.execute()
        return 0 if total <= self._limite else espera

    async def pronto(self) -> bool:
        try:
            return bool(await self._redis.ping())
        except Exception:
            return False

    async def fechar(self) -> None:
        await self._redis.aclose()


def criar_limitador(limite: int, redis_url: str | None) -> Limitador:
    if not redis_url:
        return LimitadorMemoria(limite)
    from redis.asyncio import Redis

    return LimitadorRedis(limite, Redis.from_url(redis_url, socket_timeout=2))
