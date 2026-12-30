FROM python:3.12-slim@sha256:09f7da3bc104798d0afb40bc08d23ab2da20a76130cec1f2ef170848f5d85217 AS system-base

# Advance only after reviewing a fresh vulnerability scan; an unchanged image
# must not reuse an older apt upgrade layer when security fixes are required.
ARG SYSTEM_SECURITY_REVISION=2026-11-09.1
RUN test -n "$SYSTEM_SECURITY_REVISION" \
    && apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

FROM system-base AS builder

ARG EMBEDDING_MODEL_ID=BAAI/bge-small-zh-v1.5
ARG EMBEDDING_MODEL_REVISION=7999e1d3359715c523056ef9478215996d62a620

RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH \
    HF_HOME=/tmp/huggingface
RUN --mount=type=bind,source=infra/embedding-transformers.txt,target=/tmp/embedding-transformers.txt \
    pip install --no-cache-dir --upgrade \
        pip==26.2.1 \
        wheel==0.48.0 \
        jaraco.context==6.1.2 \
    && pip install --no-cache-dir --no-deps --only-binary=:all: --require-hashes -r /tmp/embedding-transformers.txt \
    && pip install --no-cache-dir --no-deps \
        --index-url https://download.pytorch.org/whl/cpu \
        torch==2.13.0+cpu \
    && pip install --no-cache-dir \
        fastapi==0.141.1 \
        uvicorn==0.52.3 \
        sentence-transformers==5.7.0 \
        transformers==5.25.0 \
        msgpack==1.2.3 \
        certifi==2026.10.19 \
        filelock==4.2.1 \
    && pip check \
    && EMBEDDING_MODEL_ID="$EMBEDDING_MODEL_ID" \
       EMBEDDING_MODEL_REVISION="$EMBEDDING_MODEL_REVISION" \
       python -c "import os; from sentence_transformers import SentenceTransformer; model = SentenceTransformer(os.environ['EMBEDDING_MODEL_ID'], revision=os.environ['EMBEDDING_MODEL_REVISION']); vector = model.encode(['Project Snow 离线模型构建检查'], normalize_embeddings=True, show_progress_bar=False); assert vector.shape == (1, 512), vector.shape; model.save_pretrained('/models/bge-small-zh-v1.5')" \
    && rm -rf /tmp/huggingface \
    && mkdir -p /models/huggingface \
    && rm -rf \
        /opt/venv/bin/pip \
        /opt/venv/bin/pip3 \
        /opt/venv/bin/pip3.12 \
        /opt/venv/bin/wheel \
        /opt/venv/lib/python3.12/site-packages/pip \
        /opt/venv/lib/python3.12/site-packages/pip-*.dist-info \
        /opt/venv/lib/python3.12/site-packages/setuptools \
        /opt/venv/lib/python3.12/site-packages/setuptools-*.dist-info \
        /opt/venv/lib/python3.12/site-packages/wheel \
        /opt/venv/lib/python3.12/site-packages/wheel-*.dist-info

FROM system-base AS source-runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/models/huggingface \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    EMBEDDING_MODEL=/models/bge-small-zh-v1.5 \
    EMBEDDING_DIMENSION=512 \
    PATH=/opt/venv/bin:$PATH
WORKDIR /app
RUN useradd --create-home --uid 10001 embedding
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder --chown=10001:10001 /models /models
COPY infra/embedding_service.py /app/embedding_service.py
USER embedding
CMD ["python", "-m", "uvicorn", "embedding_service:app", "--host", "0.0.0.0", "--port", "8000"]

# Keep the approved serialized model and patch its existing Python environment.
# The complete source recipe remains available with --target source-runtime.
FROM ghcr.io/x1aob/project_snow-embedding@sha256:fd1e3313ae62712ee96b83ad89bbfdab8fb98e9df55741343da297deae482593 AS patched-runtime

# CI supplies the fingerprint of the current build context with --label.
LABEL io.project-snow.embedding-inputs-sha256=""
USER root
RUN set -eu; \
    other_packages() { dpkg-query -W -f='${Package} ${Architecture} ${Version}\n' | sed -E '/^(login[.]defs|passwd) /d'; }; \
    before="$(other_packages)"; \
    apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --only-upgrade --no-install-recommends --no-remove \
        login.defs passwd; \
    for package in login.defs passwd; do \
        dpkg --compare-versions "$(dpkg-query -W -f='${Version}' "$package")" ge '1:4.17.5-0+deb13u1'; \
    done; \
    for package in libc6 libc-bin; do \
        dpkg --compare-versions "$(dpkg-query -W -f='${Version}' "$package")" ge '2.41-12+deb13u6'; \
    done; \
    for package in libssl3t64 openssl openssl-provider-legacy; do \
        dpkg --compare-versions "$(dpkg-query -W -f='${Version}' "$package")" ge '3.5.10-1~deb13u1'; \
    done; \
    dpkg --compare-versions "$(dpkg-query -W -f='${Version}' libzstd1)" ge '1.5.7+dfsg-1+deb13u1'; \
    test "$before" = "$(other_packages)"; \
    rm -rf /var/lib/apt/lists/*
# The base venv has no pip. Use the Python image's installer to update only
# the reviewed wheels in that venv. Never reserialize or redownload the model.
RUN --mount=type=bind,source=infra/embedding-transformers.txt,target=/tmp/embedding-transformers.txt \
    /usr/local/bin/python -m pip --python /opt/venv install --no-cache-dir --no-deps \
        --only-binary=:all: --require-hashes -r /tmp/embedding-transformers.txt \
    && /usr/local/bin/python -m pip --python /opt/venv check \
    && /usr/local/bin/python -m pip --python /opt/venv uninstall -y setuptools
COPY infra/embedding_service.py /app/embedding_service.py
USER embedding
