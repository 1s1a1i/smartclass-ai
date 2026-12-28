FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends libpq5 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Non-root user; uploads and the SQLite file (if used) live in /app/instance
RUN useradd -m appuser && mkdir -p /app/instance/uploads && chown -R appuser /app/instance
USER appuser

EXPOSE 8000
# Run migrations, then start gunicorn. The container is safe to restart.
CMD ["sh", "-c", "flask db upgrade && gunicorn --bind 0.0.0.0:${PORT} --workers 2 --timeout 60 run:app"]
