# Code only: data/ is mounted when it runs, so no data and no key ends up in the image.
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
# pyretechnics ships as source (C); exactextract does too on ARM (C++ and GEOS)
RUN apt-get update && apt-get install -y --no-install-recommends g++ libgeos-dev
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src src
RUN uv sync --locked --no-dev

FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 libgeos-c1t64 libgomp1 && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home app
WORKDIR /app
COPY --from=build /app /app
USER app
EXPOSE 8000
HEALTHCHECK --start-period=30s CMD ["/app/.venv/bin/python", "-c", "import urllib.request as u; u.urlopen('http://localhost:8000/health')"]
CMD ["/app/.venv/bin/uvicorn", "--factory", "firerisk.api:create_app", "--host", "0.0.0.0", "--port", "8000"]
