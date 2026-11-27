FROM python:3.12-slim

# Node.js is required because the HubSpot MCP server runs as an `npx` child process.
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm \
    && rm -rf /var/lib/apt/lists/*

# Run as non-root.
RUN useradd --create-home --uid 10001 app
WORKDIR /app

COPY requirements.txt requirements-datadog.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-datadog.txt

COPY app ./app

USER app
ENV HOME=/home/app DATA_DIR=/app/data PYTHONUNBUFFERED=1
RUN mkdir -p /app/data

# Pre-cache the pinned MCP package so startup doesn't depend on npm at runtime.
# Keep this version in sync with HUBSPOT_MCP_PACKAGE in your env.
RUN npm cache add @hubspot/mcp-server@0.4.0

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
