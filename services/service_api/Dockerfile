# syntax=docker/dockerfile:1
FROM python:3.14-slim

WORKDIR /app

RUN apt-get update && apt-get install -y \
    docker.io \
    ffmpeg \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

COPY service_api/requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --no-cache-dir -r requirements.txt

RUN groupdel docker; groupadd -g 993 docker; \
    groupadd -r -g 1000 alfr3d && useradd -r -u 1000 -g alfr3d alfr3d \
    && usermod -aG docker alfr3d

COPY service_api/app.py .
COPY service_api/models.py .
COPY service_api/dependencies.py .
COPY service_api/card_views.py .
COPY service_api/stream_secrets.py .
COPY service_api/host_metrics.py .
COPY service_api/update_service.py .
COPY service_api/tree_of_alfr3d.py .
COPY VERSION .
COPY service_api/routes/ ./routes/
COPY service_api/auth/ ./auth/
COPY common/ ./common/

RUN chown -R alfr3d:alfr3d /app

COPY service_api/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 5001

# Starts as root only so entrypoint.sh can fix volume ownership and find the group that owns the
# host's docker.sock; the API itself runs as alfr3d.
ENTRYPOINT ["/entrypoint.sh"]
CMD ["python", "app.py"]
