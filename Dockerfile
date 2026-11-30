FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    WORKSPACE_DIR=/data/workspace PROVIDERS_FILE=/data/providers.json
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

RUN useradd -m -u 1000 company && mkdir -p /data/workspace && chown -R company /data
USER company

CMD ["python", "-m", "app.main"]
