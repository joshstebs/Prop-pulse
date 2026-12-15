FROM python:3.12-slim

WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend ./backend
COPY frontend ./frontend
COPY DESIGN.md ./DESIGN.md

RUN mkdir -p /app/data && useradd -m appuser && chown -R appuser:appuser /app
USER appuser

ENV PROPPULSE_DB_PATH=/app/data/proppulse.db
ENV PORT=8000
EXPOSE 8000

CMD ["sh", "-c", "cd backend && uvicorn app:app --host 0.0.0.0 --port ${PORT:-8000}"]
