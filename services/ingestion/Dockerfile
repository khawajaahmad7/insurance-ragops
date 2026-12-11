FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    TIKTOKEN_CACHE_DIR=/tmp/tiktoken

WORKDIR /app

COPY services/ingestion/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY services/common /app/common
COPY services/ingestion/app.py /app/service/app.py
COPY services/ingestion/pipeline.py /app/service/pipeline.py
COPY services/ingestion/parsers.py /app/service/parsers.py
COPY services/ingestion/worker.py /app/service/worker.py
RUN touch /app/service/__init__.py

EXPOSE 8004 8005

HEALTHCHECK --interval=20s --timeout=5s --start-period=40s --retries=5 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8004/health', timeout=3).status==200 else 1)"

CMD ["uvicorn", "service.app:app", "--host", "0.0.0.0", "--port", "8004", "--workers", "1"]
