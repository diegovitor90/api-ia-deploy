FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY servico ./servico
RUN useradd --system --no-create-home servico
USER servico

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/saude', timeout=2)"]

# exec entrega o sinal de parada ao uvicorn, que termina os pedidos em andamento.
CMD ["sh", "-c", "exec uvicorn --factory servico.app:criar_app --host 0.0.0.0 --port ${PORT} --no-access-log"]
