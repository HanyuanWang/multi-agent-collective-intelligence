# syntax=docker/dockerfile:1
ARG PYTHON_IMAGE=python:3.12-slim-bookworm
FROM ${PYTHON_IMAGE}
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    RT_DATA_DIR=/srv/research-runtime/data \
    RT_RAW_DIR=/srv/research-runtime/source-archives/raw \
    RT_WORK_DIR=/srv/research-runtime/work \
    RT_BULK_DIR=/srv/research-runtime/source-archives/bulk-snapshots \
    RT_BULK_SNAPSHOT_DIR=/srv/research-runtime/source-archives/bulk-snapshots \
    TMPDIR=/srv/research-runtime/work/tmp
WORKDIR /app
COPY requirements.txt /app/requirements.txt
COPY deploy/server/requirements-server.txt /app/deploy/server/requirements-server.txt
RUN pip install --no-cache-dir -r /app/deploy/server/requirements-server.txt \
    && useradd --uid 10001 --create-home research \
    && mkdir -p /srv/research-runtime/data /srv/research-runtime/source-archives/raw \
       /srv/research-runtime/work/tmp /srv/research-runtime/work/spill \
       /srv/research-runtime/private/share-login \
    && ln -s /srv/research-runtime/data /app/data \
    && chown -R research:research /app /srv/research-runtime
COPY --chown=10001:10001 run.py run_share.py stage_worker.py import_registry.py /app/
COPY --chown=10001:10001 rt_agent/ /app/rt_agent/
COPY --chown=10001:10001 web/ /app/web/
COPY --chown=10001:10001 config/ /app/config/
COPY --chown=10001:10001 migrations/ /app/migrations/
COPY --chown=10001:10001 scripts/provision_share_viewer.py /app/scripts/provision_share_viewer.py
COPY --chown=10001:10001 scripts/audit_server_storage_paths.py /app/scripts/audit_server_storage_paths.py
COPY --chown=10001:10001 deploy/server/ /app/deploy/server/
USER 10001:10001
CMD ["python", "run.py"]
