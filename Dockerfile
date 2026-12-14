# syntax=docker/dockerfile:1

ARG PIXI_VERSION=0.81.0

# --- builder --------------------------------------------------------------------------

FROM ghcr.io/prefix-dev/pixi:${PIXI_VERSION}-bookworm-slim AS builder

SHELL ["/bin/bash", "-euo", "pipefail", "-c"]

WORKDIR /app

COPY pyproject.toml pixi.lock ./
RUN --mount=type=cache,target=/root/.cache/rattler \
    mkdir -p src/data_upload_template \
    && touch src/data_upload_template/__init__.py \
    && pixi install --locked --environment default --skip data_upload_template

RUN .pixi/envs/default/bin/python -m compileall -q -j 0 \
        --invalidation-mode unchecked-hash .pixi/envs/default/lib >/dev/null || true

COPY src ./src
RUN .pixi/envs/default/bin/python -m compileall -q \
        --invalidation-mode unchecked-hash src

# --- runtime --------------------------------------------------------------------------

FROM gcr.io/distroless/cc-debian12:nonroot AS runtime

COPY --from=builder /app/.pixi/envs/default /app/.pixi/envs/default
COPY --from=builder /app/src /app/src

WORKDIR /app

ENV \
    PATH="/app/.pixi/envs/default/bin:${PATH}" \
    PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONFAULTHANDLER=1 \
    HOST=0.0.0.0 \
    PORT=8000

EXPOSE 8000

ENTRYPOINT ["python", "-m", "data_upload_template.main"]
