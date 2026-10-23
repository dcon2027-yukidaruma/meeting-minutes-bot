FROM python:3.12-slim
ARG INSTALL_WHISPER=false
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TIKTOKEN_CACHE_DIR=/opt/tokenizer-cache \
    HF_HOME=/data/huggingface \
    XDG_CACHE_HOME=/data/cache \
    DATA_DIR=/data
RUN apt-get update && apt-get install --no-install-recommends -y libgomp1 \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --gid 10001 minutes && useradd --uid 10001 --gid 10001 --create-home minutes
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY src ./src
COPY docs/oauth-site ./public
# uv.lock exports pinned production dependencies; optional Whisper is chosen at build time.
RUN pip install --no-cache-dir uv==0.11.3 \
    && if [ "$INSTALL_WHISPER" = true ]; then \
         uv export --frozen --no-dev --extra whisper --no-emit-project -o /tmp/requirements.txt; \
       else uv export --frozen --no-dev --no-emit-project -o /tmp/requirements.txt; fi \
    && pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt \
    && pip install --no-deps . \
    && python -c 'import tiktoken; tiktoken.get_encoding("o200k_base")' \
    && chmod -R a+rX /opt/tokenizer-cache \
    && rm /tmp/requirements.txt \
    && mkdir -p /data && chown -R 10001:10001 /data
USER 10001:10001
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 CMD ["minutes-health"]
CMD ["minutes-bot"]
