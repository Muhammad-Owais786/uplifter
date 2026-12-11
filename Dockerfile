FROM mcr.microsoft.com/dotnet/sdk:10.0

RUN apt-get update \
    && apt-get install -y --no-install-recommends git python3 python3-venv python3-pip \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home migrator

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
COPY alembic ./alembic
COPY alembic.ini ./
COPY examples ./examples
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -e ".[postgres]" \
    && mkdir -p /app/var \
    && chown -R migrator:migrator /app/var

ENV PATH="/opt/venv/bin:$PATH" \
    DOTNET_CLI_TELEMETRY_OPTOUT=1 \
    DOTNET_NOLOGO=1

USER migrator
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"
CMD ["dotnet-migrator", "serve", "--host", "0.0.0.0", "--port", "8000"]
