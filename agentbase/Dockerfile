FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

RUN useradd --create-home --uid 10001 netra \
 && mkdir -p /var/lib/netra-agents \
 && chown -R netra:netra /app /var/lib/netra-agents
USER netra

CMD ["python", "-m", "agentbase.main"]
