# syntax=docker/dockerfile:1.7

# BuildKit can build backend-deps, frontend-build, and embedding-model in
# parallel because the three stages are independent. Keep DOCKER_BUILDKIT=1.
ARG PYTHON_IMAGE=python:3.11-slim-bookworm
ARG NODE_IMAGE=node:20-bookworm-slim
ARG APT_MIRROR=mirrors.aliyun.com
ARG UV_VERSION=0.12.5
ARG UV_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG UV_EXTRA_INDEX_URL=
ARG UV_CONCURRENT_DOWNLOADS=8
ARG UV_CONCURRENT_BUILDS=4
ARG NPM_REGISTRY=https://registry.npmmirror.com
ARG MODEL_SOURCE=modelscope
ARG MODELSCOPE_MODEL_ID=AI-ModelScope/gte-large-zh
ARG MODEL_REPO=thenlper/gte-large-zh
ARG HF_ENDPOINT=https://hf-mirror.com
ARG WITH_MODEL=1


FROM ${PYTHON_IMAGE} AS python-runtime

ARG APT_MIRROR

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN set -eux; \
    if [ -n "${APT_MIRROR}" ]; then \
      sed -i \
        -e "s#deb.debian.org#${APT_MIRROR}#g" \
        -e "s#security.debian.org#${APT_MIRROR}#g" \
        /etc/apt/sources.list.d/debian.sources; \
    fi; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      ca-certificates \
      curl \
      libgomp1; \
    rm -rf /var/lib/apt/lists/*


FROM python-runtime AS backend-deps

ARG UV_VERSION
ARG UV_INDEX_URL
ARG UV_EXTRA_INDEX_URL
ARG UV_CONCURRENT_DOWNLOADS
ARG UV_CONCURRENT_BUILDS

ENV UV_INDEX_URL=${UV_INDEX_URL} \
    UV_CONCURRENT_DOWNLOADS=${UV_CONCURRENT_DOWNLOADS} \
    UV_CONCURRENT_BUILDS=${UV_CONCURRENT_BUILDS} \
    UV_LINK_MODE=copy

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends build-essential git; \
    rm -rf /var/lib/apt/lists/*

RUN --mount=type=cache,id=minicook-pip-backend,target=/root/.cache/pip,sharing=locked \
    python -m pip install \
      --index-url "${UV_INDEX_URL}" \
      "uv==${UV_VERSION}"

RUN python -m venv /opt/venv

COPY requirements.txt /tmp/minicook/requirements.txt

RUN --mount=type=cache,id=minicook-uv-backend,target=/root/.cache/uv,sharing=locked \
    set -eux; \
    extra_index_args=""; \
    if [ -n "${UV_EXTRA_INDEX_URL}" ]; then \
      extra_index_args="--extra-index-url ${UV_EXTRA_INDEX_URL}"; \
    fi; \
    uv pip install \
      --python /opt/venv/bin/python \
      --index-url "${UV_INDEX_URL}" \
      ${extra_index_args} \
      --upgrade \
      -r /tmp/minicook/requirements.txt


FROM ${NODE_IMAGE} AS frontend-build

ARG NPM_REGISTRY

ENV NPM_CONFIG_REGISTRY=${NPM_REGISTRY}

WORKDIR /src/frontend

COPY frontend/package.json frontend/package-lock.json ./

RUN --mount=type=cache,id=minicook-npm,target=/root/.npm,sharing=locked \
    npm ci \
      --registry "${NPM_REGISTRY}" \
      --prefer-offline \
      --no-audit \
      --fund=false

COPY frontend/ ./

RUN npm run build


FROM python-runtime AS embedding-model

ARG UV_VERSION
ARG UV_INDEX_URL
ARG MODEL_SOURCE
ARG MODELSCOPE_MODEL_ID
ARG MODEL_REPO
ARG HF_ENDPOINT
ARG WITH_MODEL

ENV MODEL_SOURCE=${MODEL_SOURCE} \
    MODELSCOPE_MODEL_ID=${MODELSCOPE_MODEL_ID} \
    MODEL_REPO=${MODEL_REPO} \
    HF_ENDPOINT=${HF_ENDPOINT} \
    MODEL_DIR=/opt/minicook/models/gte-large-zh

RUN --mount=type=cache,id=minicook-pip-model,target=/root/.cache/pip,sharing=locked \
    python -m pip install \
      --index-url "${UV_INDEX_URL}" \
      "uv==${UV_VERSION}"

RUN --mount=type=cache,id=minicook-uv-model,target=/root/.cache/uv,sharing=locked \
    --mount=type=cache,id=minicook-modelscope,target=/root/.cache/modelscope,sharing=locked \
    --mount=type=cache,id=minicook-huggingface,target=/root/.cache/huggingface,sharing=locked \
    set -eux; \
    mkdir -p "${MODEL_DIR}"; \
    if [ "${WITH_MODEL}" = "0" ]; then \
      echo "embedding model download disabled (WITH_MODEL=0)"; \
    elif [ "${MODEL_SOURCE}" = "modelscope" ]; then \
      uv pip install --system --index-url "${UV_INDEX_URL}" modelscope; \
      python -c 'import os; from modelscope import snapshot_download; snapshot_download(os.environ["MODELSCOPE_MODEL_ID"], local_dir=os.environ["MODEL_DIR"]); print("model ready:", os.environ["MODEL_DIR"])'; \
    elif [ "${MODEL_SOURCE}" = "huggingface" ] || [ "${MODEL_SOURCE}" = "hf" ]; then \
      uv pip install --system --index-url "${UV_INDEX_URL}" huggingface-hub; \
      python -c 'import os; from huggingface_hub import snapshot_download; snapshot_download(repo_id=os.environ["MODEL_REPO"], local_dir=os.environ["MODEL_DIR"]); print("model ready:", os.environ["MODEL_DIR"])'; \
    else \
      echo "unknown MODEL_SOURCE=${MODEL_SOURCE}" >&2; \
      exit 1; \
    fi; \
    if [ "${WITH_MODEL}" != "0" ]; then \
      test -f "${MODEL_DIR}/config.json"; \
      test -f "${MODEL_DIR}/modules.json"; \
    fi


FROM python-runtime AS runtime

ENV PATH=/opt/venv/bin:$PATH \
    HOST=0.0.0.0 \
    PORT=8000 \
    MINICOOK_EMBEDDING_MODEL_DIR=/app/models/gte-large-zh \
    MINICOOK_EXCEL_RAG_INDEX_DIR=/app/backend/.cache/excel_rag

WORKDIR /app

COPY --from=backend-deps /opt/venv /opt/venv
COPY . .
COPY --from=frontend-build /src/frontend/dist ./frontend/dist
COPY --from=embedding-model /opt/minicook/models/gte-large-zh ./models/gte-large-zh

RUN set -eux; \
    test -f /app/backend/.cache/excel_rag/manifest.json || { \
      echo 'missing prebuilt Excel RAG index: backend/.cache/excel_rag/manifest.json' >&2; \
      exit 1; \
    }; \
    groupadd --gid 10001 minicook; \
    useradd --uid 10001 --gid minicook --create-home --shell /usr/sbin/nologin minicook; \
    mkdir -p /app/data /app/backend/.cache; \
    chown minicook:minicook /app; \
    chown -R minicook:minicook /app/data; \
    chown minicook:minicook /app/backend/.cache

USER minicook

EXPOSE 8000
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/retrieval/status', timeout=4)" || exit 1

CMD ["python", "-m", "uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8000"]
