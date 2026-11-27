# ForgeAI backend (FastAPI). Small enough for free-tier hosts: no torch, ONNX embeddings.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    APP_ENV=production EMBEDDING_PROVIDER=fastembed EMBEDDING_MODEL=BAAI/bge-small-en-v1.5 \
    HF_HOME=/tmp/hf FASTEMBED_CACHE_PATH=/tmp/fastembed

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY prompts ./prompts
COPY scripts ./scripts
COPY demos ./demos
COPY run.py .

RUN useradd --create-home forge && chown -R forge /app
USER forge

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/health', timeout=4)"
# Render injects $PORT; bind to 0.0.0.0. One worker: background jobs run in-process.
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --proxy-headers"]
