FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_SYSTEM_PYTHON=1 \
    PNPM_HOME="/root/.local/share/pnpm" \
    npm_config_manage_package_manager_versions=false \
    PATH="/root/.opencode/bin:/root/.local/bin:/root/.local/share/pnpm:${PATH}"

RUN apt-get update \
    && apt-get install -y --no-install-recommends git curl ca-certificates gnupg \
    && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && npm install -g pnpm @google/gemini-cli \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL https://opencode.ai/install | bash \
    && git config --global --add safe.directory '*' \
    && printf '%s\n' \
        'store-dir=/root/.pnpm-store' \
        'package-import-method=copy' \
        'node-linker=hoisted' \
        'manage-package-manager-versions=false' \
        > /root/.npmrc

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

RUN opencode --version \
    && gemini --version \
    && git --version \
    && node --version \
    && pnpm --version \
    && python --version \
    && uv --version

COPY pyproject.toml ./
RUN uv sync --no-dev --no-install-project

COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./

EXPOSE 8000

CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
