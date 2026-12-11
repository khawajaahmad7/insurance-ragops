FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/models/hf \
    TOKENIZERS_PARALLELISM=false

WORKDIR /eval

RUN apt-get update && apt-get install -y --no-install-recommends \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY evaluation/requirements.txt /tmp/requirements.txt
# Prefer the CPU-only torch wheel; fall back to the default wheel if unavailable.
RUN pip install --no-cache-dir "torch==2.5.1+cpu" \
        --extra-index-url https://download.pytorch.org/whl/cpu \
    || pip install --no-cache-dir "torch==2.5.1" \
    || pip install --no-cache-dir "torch"
RUN pip install --no-cache-dir -r /tmp/requirements.txt

COPY evaluation /eval
RUN mkdir -p /eval/results

CMD ["python", "run_ragas.py"]
