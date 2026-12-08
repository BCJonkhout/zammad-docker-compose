# checkov:skip=CKV_DOCKER_2:healthcheck staat in docker-compose.override.yml
# checkov:skip=CKV_DOCKER_3:leest de 0600-tokenbestanden onder /run/prudai-secrets als root
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY app.py /app/app.py
COPY triage_shadow.py /app/triage_shadow.py
COPY prudai_glitchtip.py /app/prudai_glitchtip.py
ARG GIT_SHA=onbekend
ENV GIT_SHA=$GIT_SHA
COPY entrypoint.sh /app/entrypoint.sh
RUN chmod +x /app/entrypoint.sh

EXPOSE 8081

CMD ["/app/entrypoint.sh"]
