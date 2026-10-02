# End-to-end smoke test image (simulated headset + professor). See scripts/smoke-test.sh.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /test
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY smoke_test.py .

CMD ["python", "smoke_test.py"]
