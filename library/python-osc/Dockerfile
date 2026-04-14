FROM python:3.11-slim

RUN useradd -m -u 1001 appuser \
    && pip install --no-cache-dir python-osc

WORKDIR /app
COPY app/ /app/

USER appuser

HEALTHCHECK --interval=5s --timeout=3s --retries=3 \
    CMD pgrep -f main.py || exit 1

CMD ["python", "main.py"]
