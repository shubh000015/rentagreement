# One image for both the API and the Streamlit UI.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# WeasyPrint runtime (Pango/HarfBuzz) + Noto fonts with Devanagari coverage for Hindi output.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 libjpeg62-turbo \
      fonts-noto-core fonts-noto-extra curl \
 && rm -rf /var/lib/apt/lists/* \
 && fc-cache -f

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY rentagreement ./rentagreement
# BuildKit cache mount: code edits re-run this layer but reuse already-downloaded wheels.
RUN --mount=type=cache,target=/root/.cache/pip pip install ".[pdf,ui]"

COPY legal ./legal
COPY ui ./ui
COPY scripts ./scripts
COPY examples ./examples

RUN useradd --create-home --uid 10001 app \
 && mkdir -p /data/documents && chown -R app:app /data /app
USER app

ENV LEGAL_DIR=/app/legal STORAGE_DIR=/data/documents
EXPOSE 8000 8501
CMD ["uvicorn", "rentagreement.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
