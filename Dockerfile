FROM python:3.12-slim

ARG INSTALL_AI=false

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends libpq5 \
    && if [ "$INSTALL_AI" = "true" ]; then \
        apt-get install -y --no-install-recommends libglib2.0-0 libsm6 libxext6 libxrender1; \
    fi \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt requirements-ai.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && if [ "$INSTALL_AI" = "true" ]; then \
        pip install --no-cache-dir -r requirements-ai.txt \
        && pip install --no-cache-dir --no-deps face_recognition==1.4.4; \
    fi

COPY . .

# Non-root user; writable /app/instance fallback for ephemeral local uploads/testing
RUN useradd -m appuser && mkdir -p /app/instance/uploads && chown -R appuser /app/instance
USER appuser

EXPOSE 8080
# Run database migrations, then start gunicorn bound to 0.0.0.0:$PORT (Cloud Run standard).
CMD ["sh", "-c", "flask db upgrade && gunicorn --bind 0.0.0.0:${PORT:-8080} --workers 1 --threads 8 --timeout 120 run:app"]
