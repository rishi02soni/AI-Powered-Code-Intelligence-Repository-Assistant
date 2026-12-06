FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv
ENV PATH="/app/.venv/bin:$PATH" UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY --chmod=644 pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-cache
RUN groupadd --system codeatlas && useradd --system --gid codeatlas codeatlas \
    && mkdir data && chown codeatlas:codeatlas data
COPY --chmod=644 alembic.ini ./
COPY --chmod=u=rwX,go=rX migrations ./migrations
COPY --chmod=u=rwX,go=rX app ./app

USER codeatlas
EXPOSE 8100
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8100", "--proxy-headers", "--forwarded-allow-ips", "*"]
