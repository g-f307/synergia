FROM docker.io/library/python:3.14-alpine

ARG SYNERGIA_BUILD_REVISION=unknown
LABEL org.opencontainers.image.revision=$SYNERGIA_BUILD_REVISION

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/opt/synergia/backend \
    SYNERGIA_BUILD_REVISION=$SYNERGIA_BUILD_REVISION

WORKDIR /opt/synergia/backend

COPY backend/requirements-py314.lock requirements-py314.lock
RUN apk upgrade --no-cache \
    && python -m pip install --no-cache-dir --require-hashes -r requirements-py314.lock \
    && python -m pip check \
    && python -m pip uninstall --yes pip

RUN addgroup --gid 10001 --system synergia \
    && adduser --uid 10001 --ingroup synergia --system \
        --home /opt/synergia --no-create-home synergia \
    && mkdir -p \
        /var/lib/synergia/imports \
        /var/lib/synergia/avatars \
        /var/lib/synergia/email-capture \
    && chown -R synergia:synergia /var/lib/synergia

COPY --chown=synergia:synergia backend/app app
COPY --chown=synergia:synergia scripts/apply_migrations.py scripts/apply_migrations.py
COPY --chown=synergia:synergia scripts/provision_db_roles.py scripts/provision_db_roles.py
COPY --chown=synergia:synergia scripts/container_entrypoint.py scripts/container_entrypoint.py
COPY --chown=synergia:synergia scripts/smoke_containers.py scripts/smoke_containers.py
COPY --chown=synergia:synergia scripts/process_email_notifications.py scripts/process_email_notifications.py
COPY --chown=synergia:synergia scripts/process_graylog.py scripts/process_graylog.py
COPY --chown=synergia:synergia scripts/reconcile_smtp_delivery.py scripts/reconcile_smtp_delivery.py
COPY --chown=synergia:synergia scripts/smoke_smtp_delivery.py scripts/smoke_smtp_delivery.py
COPY --chown=synergia:synergia database/migrations database/migrations

USER 10001:10001
EXPOSE 8000

ENTRYPOINT ["python", "scripts/container_entrypoint.py"]
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
