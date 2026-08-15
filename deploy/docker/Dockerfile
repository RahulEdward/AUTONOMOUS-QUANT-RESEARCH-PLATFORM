# ==============================================================================
# AQRP - production image
#
# Multi-stage: the builder holds the toolchain, the runtime holds only what is
# needed to run. The result is smaller and, more importantly, has a smaller
# attack surface - a compiler in a production image is a liability.
#
# Build from the repository root:
#     docker build -f deploy/docker/Dockerfile -t aqrp:local .
# ==============================================================================

# --- builder ------------------------------------------------------------------
FROM python:3.12-slim-bookworm AS builder

# Byte-compiled files and pip's cache are useless in an image layer.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

# Dependencies are installed from the lock file before the source is copied, so
# the layer is reused on every source-only change.
COPY requirements.txt ./
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt

COPY pyproject.toml README.md LICENSE ./
COPY src/ ./src/
RUN /opt/venv/bin/pip install --no-cache-dir --no-deps .

# --- runtime ------------------------------------------------------------------
FROM python:3.12-slim-bookworm AS runtime

LABEL org.opencontainers.image.title="AQRP" \
      org.opencontainers.image.description="Autonomous Quantitative Research Platform" \
      org.opencontainers.image.licenses="Proprietary" \
      org.opencontainers.image.source="https://github.com/aqrp/platform"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    AQRP_ROOT_DIR=/app \
    AQRP_PROFILE=production

# The image has no repository markers on disk, so root detection cannot work;
# AQRP_ROOT_DIR above is what makes path resolution deterministic here.

# Run as an unprivileged user. A research platform reads mounted market data and
# writes artefacts; neither needs root, and a container escape should not start
# from it.
RUN groupadd --system --gid 1000 aqrp \
 && useradd --system --uid 1000 --gid aqrp --create-home --home-dir /home/aqrp aqrp

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY --chown=aqrp:aqrp config/ ./config/
COPY --chown=aqrp:aqrp architecture.yaml ./

# var/ is the entire runtime output tree and datasets/ is the market-data root.
# Both are declared volumes so an operator mounts durable storage rather than
# discovering that a container restart lost a week of experiment records.
RUN mkdir -p /app/var /app/datasets && chown -R aqrp:aqrp /app
VOLUME ["/app/var", "/app/datasets"]

USER aqrp

# Exercises configuration, the workspace, logging and the plugin set - the same
# checks an operator would run by hand.
HEALTHCHECK --interval=60s --timeout=15s --start-period=20s --retries=3 \
    CMD ["aqrp", "--json", "doctor"]

ENTRYPOINT ["aqrp"]
CMD ["doctor"]
