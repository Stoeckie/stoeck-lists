# stoeck-lists: non-root, works with a read-only root file system (only /data is written)
ARG PYTHON=python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

FROM ${PYTHON} AS deps
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --disable-pip-version-check --require-hashes --only-binary=:all: \
        --target /opt/deps -r /tmp/requirements.txt

FROM ${PYTHON}
RUN useradd --system --uid 10001 --user-group --home-dir /data --no-create-home --shell /usr/sbin/nologin stoeck \
    && mkdir /data && chown 10001:10001 /data && chmod 700 /data
COPY --from=deps /opt/deps /opt/deps
COPY stoeck_lists /opt/app/stoeck_lists
RUN python -m compileall -q /opt/app /opt/deps
ENV PYTHONPATH=/opt/app:/opt/deps PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 STOECK_LISTS_DATA=/data
USER 10001:10001
WORKDIR /data
VOLUME /data
EXPOSE 8791
HEALTHCHECK --interval=60s --timeout=5s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8791/healthz', timeout=3)"]
ENTRYPOINT ["python", "-m", "stoeck_lists"]
# inside the container on all interfaces; compose publishes it on 127.0.0.1 of the host only
CMD ["serve", "--listen", "0.0.0.0:8791"]
