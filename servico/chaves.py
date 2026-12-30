"""Gera uma chave de acesso: python -m servico.chaves nome-do-cliente"""

import hashlib
import re
import secrets
import sys


def resumir(chave: str) -> str:
    # SHA-256 simples basta aqui: a chave é aleatória e longa, não uma senha de pessoa.
    return hashlib.sha256(chave.encode()).hexdigest()


def main() -> None:
    if len(sys.argv) != 2 or not re.fullmatch(r"[\w-]{1,40}", sys.argv[1]):
        sys.exit("Uso: python -m servico.chaves nome-do-cliente")
    chave = "sk_" + secrets.token_urlsafe(32)
    print(f"Chave (entregue ao cliente, não será mostrada de novo): {chave}")
    print(f"Adicione em API_KEYS: {sys.argv[1]}:{resumir(chave)}")


if __name__ == "__main__":
    main()
