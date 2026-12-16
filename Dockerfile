FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    COVERS_CONFIG=/config/config.json

# Pick up Debian's latest security fixes on every build
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/*

RUN useradd --uid 1000 --create-home app \
 && mkdir -p /data /config \
 && chown app:app /data

# pip is only needed to install Pillow, so it is removed afterwards (the app itself uses the standard library)
RUN pip install --no-cache-dir pillow \
 && pip uninstall -y pip setuptools wheel

WORKDIR /app
COPY covers.py .

USER app
VOLUME /data
EXPOSE 8099

HEALTHCHECK --interval=60s --timeout=5s --start-period=30s \
  CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:%s/health'%os.environ.get('PORT','8099'),timeout=3)" || exit 1

CMD ["python", "covers.py", "serve"]
