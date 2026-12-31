# QuantEngine persistent worker (PAPER/RESEARCH ONLY).
# Build context: repository root. Runtime state lives on the /data volume.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LOCALAPPDATA=/data \
    QUANTENGINE_HOME=/data \
    PAPER_OPERATOR_AUTH_DB=/data/operator-auth/operators.sqlite3 \
    PAPER_WORKSTATION_APP_API_ENABLED=True \
    PAPER_LOCAL_DEVELOPMENT_AUTH=True \
    PAPER_MONITORING_TOKEN=""

RUN groupadd -r quantengine && useradd -r -g quantengine -d /data quantengine \
    && mkdir -p /data && chown quantengine:quantengine /data

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN chown -R quantengine:quantengine /app /data

USER quantengine
EXPOSE 8788 8789
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8789/api/workstation/v1/setup/status', timeout=5).status==200 else 1)"

ENTRYPOINT ["python", "deploy/worker/entrypoint.py"]
