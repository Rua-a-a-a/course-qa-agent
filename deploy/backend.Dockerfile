FROM python:3.11-slim-bookworm
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_DATASETS_OFFLINE=1 \
    ANONYMIZED_TELEMETRY=False TZ=Asia/Shanghai
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates libgomp1 libstdc++6 tzdata \
    && rm -rf /var/lib/apt/lists/*
# Match the existing project CUDA build, installing from the official index.
ARG TORCH_VERSION=2.12.1
RUN pip install --no-cache-dir "torch==${TORCH_VERSION}+cu130" --index-url https://download.pytorch.org/whl/cu130
COPY requirements.txt requirements-docker.txt ./
RUN pip install --no-cache-dir -r requirements-docker.txt \
    && pip check \
    && python -c "import torch; assert torch.__version__ == '${TORCH_VERSION}+cu130', torch.__version__"
COPY app/ ./app/
COPY scripts/ ./scripts/
COPY deploy/seed_schema.sql ./deploy/seed_schema.sql
COPY evaluation/datasets/ ./evaluation/datasets/
RUN mkdir -p /app/data /app/evaluation/results /app/models
EXPOSE 8000
CMD ["sh", "-c", "python -m scripts.deployment.initialize --check && exec python -m uvicorn app.api.main:app --host 0.0.0.0 --port 8000"]
