FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    HF_HOME=/models/hf \
    TRANSFORMERS_CACHE=/models/hf \
    TOKENIZERS_PARALLELISM=false

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY services/embedding/requirements.txt /app/requirements.txt
# Prefer the CPU-only torch wheel; fall back to the default wheel if unavailable.
RUN pip install --no-cache-dir "torch==2.5.1+cpu" \
        --extra-index-url https://download.pytorch.org/whl/cpu \
    || pip install --no-cache-dir "torch==2.5.1" \
    || pip install --no-cache-dir "torch"
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY services/common /app/common
COPY services/embedding/app.py /app/service/app.py
RUN touch /app/service/__init__.py

EXPOSE 8001

HEALTHCHECK --interval=20s --timeout=5s --start-period=300s --retries=5 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8001/health', timeout=3).status==200 else 1)"

CMD ["uvicorn", "service.app:app", "--host", "0.0.0.0", "--port", "8001", "--workers", "1"]
