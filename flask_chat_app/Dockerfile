FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app.py ./
COPY templates ./templates
COPY static ./static

RUN useradd --system --uid 10001 dashboard
USER dashboard

# One worker (Socket.IO keeps per-connection state in memory), CHAT_THREADS threads.
CMD ["sh", "-c", "exec gunicorn --workers 1 --threads \"$CHAT_THREADS\" --bind 0.0.0.0:\"$CHAT_INTERNAL_PORT\" --log-level info app:app"]
