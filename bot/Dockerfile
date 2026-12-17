# ============================================================================
# Adore Bot - Production image
#   builder : resolves dependencies from uv.lock into /app/.venv
#   runtime : slim image with only runtime libraries, the venv and the bot
# ============================================================================
ARG PYTHON_VERSION=3.11

# ----------------------------------------------------------------------------
# Builder
# ----------------------------------------------------------------------------
FROM python:${PYTHON_VERSION}-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

# git: discord.py is pinned to a commit on GitHub
# build-essential / libffi-dev / libsodium-dev: fallback builds for voice deps
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        git \
        libffi-dev \
        libsodium-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependency layer: only rebuilt when pyproject.toml or uv.lock change
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    uv sync --frozen --no-dev --no-install-project

# ----------------------------------------------------------------------------
# Runtime
# ----------------------------------------------------------------------------
FROM python:${PYTHON_VERSION}-slim AS runtime

# ffmpeg      : music playback (FFmpegOpusAudio) and media commands
# libsodium23 : PyNaCl (Discord voice encryption)
# libffi8     : PyNaCl / cffi
# tini        : signal forwarding and zombie reaping for the long-lived process
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        libffi8 \
        libsodium23 \
        tini \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

RUN useradd --create-home --uid 10001 adore

WORKDIR /app
COPY --from=builder --chown=adore:adore /app/.venv /app/.venv

# Fail the build if voice support is missing
RUN python -c "from discord.voice_client import has_nacl; assert has_nacl, 'PyNaCl unavailable'"

COPY --chown=adore:adore adore ./adore
COPY --chown=adore:adore adore-asset ./adore-asset

RUN mkdir -p /app/adore/logs /app/adore-asset/cookies && chown -R adore:adore /app/adore/logs /app/adore-asset/cookies

# Commit the image was built from (set by CI), shown in logs and useful for rollbacks
ARG GIT_SHA=unknown
ENV ADORE_VERSION=${GIT_SHA}
LABEL org.opencontainers.image.source="https://github.com/pxllre/bloob" \
      org.opencontainers.image.revision="${GIT_SHA}"

USER adore

# main.py uses relative paths (events/, handlers/, commands/), so it runs from /app/adore
WORKDIR /app/adore

ENTRYPOINT ["tini", "--"]
CMD ["python", "main.py"]
