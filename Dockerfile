FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV HOST=0.0.0.0 \
    PORT=8799
EXPOSE 8799

VOLUME ["/app/output", "/app/uploads", "/app/data"]

CMD ["sh", "-c", "python server.py --host 0.0.0.0 --port ${PORT:-8799}"]
