FROM docker.io/library/node:22-bookworm-slim AS node-runtime

FROM docker.io/library/python:3.12-slim-bookworm

ARG SYNERGIA_BUILD_REVISION=unknown
LABEL org.opencontainers.image.revision=$SYNERGIA_BUILD_REVISION

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/opt/synergia/backend \
    HOME=/tmp \
    XDG_CONFIG_HOME=/tmp/.config \
    XDG_CACHE_HOME=/tmp/.cache \
    SYNERGIA_BUILD_REVISION=$SYNERGIA_BUILD_REVISION \
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 \
    E2E_BROWSER_EXECUTABLE_PATH=/usr/bin/chromium \
    NFP_RPA_HEADLESS=true \
    NFP_PYTHON=/usr/local/bin/python

WORKDIR /opt/synergia/backend

COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node-runtime /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -sf /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -sf /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        ca-certificates \
        chromium \
        fonts-liberation \
        libglib2.0-0 \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements-py312.lock requirements-py312.lock
RUN python -m pip install --no-cache-dir --default-timeout=120 --retries 5 --require-hashes -r requirements-py312.lock

COPY integrations/nfp-rpa/requirements-ocr.lock requirements-ocr.lock
RUN python -m pip install --no-cache-dir --default-timeout=120 --retries 5 --require-hashes -r requirements-ocr.lock \
    && python -m pip check \
    && python -m pip uninstall --yes pip \
    && mkdir -p /opt/synergia/backend/.venv/bin \
    && ln -sf /usr/local/bin/python /opt/synergia/backend/.venv/bin/python

COPY integrations/nfp-rpa/package.json integrations/nfp-rpa/package-lock.json /opt/synergia/web/
RUN npm --prefix /opt/synergia/web ci --omit=dev --no-audit --no-fund \
    && npm cache clean --force

RUN groupadd --gid 10001 --system synergia \
    && useradd --uid 10001 --gid 10001 --system \
        --home-dir /opt/synergia --no-create-home synergia \
    && mkdir -p \
        /var/lib/synergia/imports \
        /var/lib/synergia/avatars \
        /var/lib/synergia/email-capture \
        /opt/synergia/integrations/nfp-rpa/downloads \
        /run/synergia-nfp-rpa \
    && ln -s /run/synergia-nfp-rpa/.env /opt/synergia/integrations/nfp-rpa/.env \
    && chown -R synergia:synergia /var/lib/synergia /opt/synergia/integrations

COPY --chown=synergia:synergia backend/app app
COPY --chown=synergia:synergia scripts/apply_migrations.py scripts/apply_migrations.py
COPY --chown=synergia:synergia scripts/provision_db_roles.py scripts/provision_db_roles.py
COPY --chown=synergia:synergia scripts/container_entrypoint.py scripts/container_entrypoint.py
COPY --chown=synergia:synergia scripts/smoke_containers.py scripts/smoke_containers.py
COPY --chown=synergia:synergia database/migrations database/migrations
COPY --chown=synergia:synergia integrations/nfp-rpa/src /opt/synergia/integrations/nfp-rpa/src

USER 10001:10001

ENTRYPOINT ["python", "scripts/container_entrypoint.py"]
CMD ["python", "-m", "app.nfp_worker"]
