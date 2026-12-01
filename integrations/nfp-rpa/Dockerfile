FROM docker.io/library/node:22-bookworm-slim AS node-runtime
WORKDIR /opt/synergia/web
COPY integrations/nfp-rpa/package.json integrations/nfp-rpa/package-lock.json ./
RUN PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm ci --omit=dev --no-audit --no-fund \
    && PLAYWRIGHT_BROWSERS_PATH=/opt/synergia/ms-playwright ./node_modules/.bin/playwright install chromium \
    && npm cache clean --force

FROM cgr.dev/chainguard/wolfi-base

ARG SYNERGIA_BUILD_REVISION=unknown
LABEL org.opencontainers.image.revision=$SYNERGIA_BUILD_REVISION

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/opt/synergia/backend \
    HOME=/tmp \
    XDG_CONFIG_HOME=/tmp/.config \
    XDG_CACHE_HOME=/tmp/.cache \
    SYNERGIA_BUILD_REVISION=$SYNERGIA_BUILD_REVISION \
    PLAYWRIGHT_BROWSERS_PATH=/opt/synergia/ms-playwright \
    NFP_RPA_HEADLESS=true \
    NFP_PYTHON=/usr/bin/python

WORKDIR /opt/synergia/backend

RUN apk update \
    && apk upgrade --no-cache \
    && apk add --no-cache \
        alsa-lib \
        at-spi2-core \
        ca-certificates \
        cairo \
        cups-libs \
        dbus-libs \
        font-opensans \
        fontconfig \
        glib \
        libatk-1.0 \
        libatk-bridge-2.0 \
        libdrm \
        libexpat1 \
        libgomp \
        libnspr \
        libnss \
        libstdc++ \
        libudev \
        libx11 \
        libxcb \
        libxcomposite \
        libxdamage \
        libxext \
        libxfixes \
        libxkbcommon \
        libxrandr \
        libxshmfence \
        mesa-gbm \
        pango \
        python-3.12 \
        py3.12-pip

COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node-runtime /opt/synergia/web/node_modules /opt/synergia/web/node_modules
COPY --from=node-runtime /opt/synergia/ms-playwright /opt/synergia/ms-playwright

COPY backend/requirements-py312.lock requirements-py312.lock
RUN python -m pip install --no-cache-dir --default-timeout=120 --retries 5 --require-hashes -r requirements-py312.lock

COPY integrations/nfp-rpa/requirements-ocr.lock requirements-ocr.lock
RUN python -m pip install --no-cache-dir --default-timeout=120 --retries 5 --require-hashes -r requirements-ocr.lock \
    && python -m pip check \
    && apk del --no-cache py3.12-pip \
    && mkdir -p /opt/synergia/backend/.venv/bin \
    && ln -sf /usr/bin/python /opt/synergia/backend/.venv/bin/python

RUN addgroup -g 10001 -S synergia \
    && adduser -u 10001 -G synergia -S -h /opt/synergia -H synergia \
    && mkdir -p \
        /var/lib/synergia/imports \
        /var/lib/synergia/avatars \
        /var/lib/synergia/email-capture \
        /opt/synergia/integrations/nfp-rpa/downloads \
        /run/synergia-nfp-rpa \
    && ln -s /run/synergia-nfp-rpa/.env /opt/synergia/integrations/nfp-rpa/.env \
    && chown -R synergia:synergia /var/lib/synergia /opt/synergia/integrations /opt/synergia/ms-playwright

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
