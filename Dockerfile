FROM python:3.12-alpine

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && adduser -D -H radio \
    && mkdir /data && chown radio /data

COPY app ./app
COPY static ./static

USER radio
VOLUME /data
EXPOSE 8088
HEALTHCHECK --interval=60s --timeout=5s --start-period=10s \
    CMD wget -q -O /dev/null http://127.0.0.1:8088/api/ping || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8088", "--no-access-log", "--timeout-graceful-shutdown", "3"]
