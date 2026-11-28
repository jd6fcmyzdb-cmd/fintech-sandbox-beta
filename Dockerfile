FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080 \
    MARKET_PROVIDER=yahoo \
    SANDBOX_BIND_HOST=0.0.0.0 \
    SANDBOX_HOSTED=1 \
    SANDBOX_REQUIRE_DATABASE=1 \
    SANDBOX_AUTO_PUSH=1 \
    SANDBOX_DATA_DIR=/data

WORKDIR /app
COPY requirements.txt ./
RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-17 age \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 sandbox \
    && useradd --uid 10001 --gid sandbox --no-create-home sandbox \
    && mkdir -p /data \
    && chown sandbox:sandbox /data \
    && chmod 770 /data

COPY --chown=sandbox:sandbox app/ ./app/
ENV HOME=/data
USER 10001:10001
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3)"
CMD ["python", "app/server.py"]
