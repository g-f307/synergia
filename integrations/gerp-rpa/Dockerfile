FROM docker.io/library/node:22-bookworm-slim AS node-runtime
WORKDIR /opt/synergia/web
COPY integrations/nfp-rpa/package.json integrations/nfp-rpa/package-lock.json ./
RUN PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm ci --omit=dev --no-audit --no-fund \
    && PLAYWRIGHT_BROWSERS_PATH=/opt/synergia/ms-playwright ./node_modules/.bin/playwright install chromium \
    && npm cache clean --force

FROM cgr.dev/chainguard/wolfi-base AS itw-fetch
RUN apk update \
    && apk add --no-cache curl unzip \
    && curl -fsSL https://github.com/AdoptOpenJDK/IcedTea-Web/releases/download/icedtea-web-1.8.8/icedtea-web-1.8.8.portable.bin.zip -o /tmp/itw.zip \
    && echo '5607de0e863ed487338082a5fbdcd094326cd08d15c1cc4d7a876d798304a4fb  /tmp/itw.zip' | sha256sum -c - \
    && unzip -q /tmp/itw.zip -d /opt/icedtea-web \
    && rm -f /tmp/itw.zip \
    && chmod +x /opt/icedtea-web/icedtea-web-image/bin/javaws.sh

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
    GERP_RPA_DISPLAY_MODE=isolated \
    GERP_RPA_PYTHON=/usr/bin/python \
    JAVA_HOME=/usr/lib/jvm/default-jvm \
    PATH="/usr/local/bin:/usr/lib/jvm/default-jvm/bin:${PATH}" \
    GERP_ITW_PUBLISHER_STORE=/opt/synergia/gerp-trust/trusted.certs

WORKDIR /opt/synergia/backend

RUN apk update \
    && apk upgrade --no-cache \
    && apk add --no-cache \
        alsa-lib \
        at-spi2-core \
        bash \
        ca-certificates \
        cairo \
        coreutils \
        cups-libs \
        dbus \
        dbus-libs \
        dbus-x11 \
        font-liberation \
        fontconfig \
        glib \
        imagemagick-7 \
        libatk-1.0 \
        libatk-bridge-2.0 \
        libdrm \
        libexpat1 \
        libgomp \
        libnss \
        libstdc++ \
        libudev \
        libx11 \
        libxcb \
        libxcomposite \
        libxdamage \
        libxext \
        libxfixes \
        libxi \
        libxinerama \
        libxkbcommon \
        libxrandr \
        libxrender \
        libxshmfence \
        libxtst \
        mesa-gbm \
        openbox \
        openjdk-8-default-jvm \
        openjdk-8-jre \
        pango \
        py3.12-pip \
        python-3.12 \
        tesseract \
        tesseract-eng \
        xauth \
        xprop \
        Xvfb \
        xvfb-run \
    && printf '%s\n' \
        '<?xml version="1.0"?>' \
        '<!DOCTYPE fontconfig SYSTEM "fonts.dtd">' \
        '<fontconfig>' \
        '  <alias><family>sans-serif</family><prefer><family>Liberation Sans</family></prefer></alias>' \
        '  <alias><family>Dialog</family><prefer><family>Liberation Sans</family></prefer></alias>' \
        '</fontconfig>' > /etc/fonts/local.conf \
    && fc-cache -f

RUN apk add --no-cache xkbcomp

COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node-runtime /opt/synergia/web/node_modules /opt/synergia/web/node_modules
COPY --from=node-runtime /opt/synergia/ms-playwright /opt/synergia/ms-playwright
COPY --from=itw-fetch /opt/icedtea-web /opt/icedtea-web

COPY backend/requirements-py312.lock requirements-py312.lock
RUN python -m pip install --no-cache-dir --default-timeout=300 --retries 10 --require-hashes -r requirements-py312.lock

COPY integrations/nfp-rpa/requirements-ocr.lock requirements-ocr.lock
RUN python -m pip install --no-cache-dir --default-timeout=300 --retries 10 --require-hashes -r requirements-ocr.lock

COPY integrations/gerp-rpa/requirements-desktop.lock requirements-desktop.lock
RUN python -m pip install --no-cache-dir --default-timeout=300 --retries 10 --require-hashes -r requirements-desktop.lock \
    && python -m pip check \
    && apk del --no-cache py3.12-pip \
    && mkdir -p /opt/synergia/backend/.venv/bin /usr/local/bin \
    && ln -sf /usr/bin/python /opt/synergia/backend/.venv/bin/python \
    && printf '#!/bin/sh\nexport JAVA_HOME=/usr/lib/jvm/default-jvm\nexport ITW_HOME=/opt/icedtea-web/icedtea-web-image\nexport PATH="$JAVA_HOME/bin:$PATH"\nexec /opt/icedtea-web/icedtea-web-image/bin/javaws.sh "$@"\n' > /usr/local/bin/javaws \
    && chmod +x /usr/local/bin/javaws \
    && ln -sfn /usr/local/bin/javaws /usr/bin/javaws

RUN addgroup -g 10001 -S synergia \
    && adduser -u 10001 -G synergia -S -h /opt/synergia -H synergia \
    && mkdir -p /run/synergia-gerp-rpa /opt/synergia/integrations /opt/synergia/gerp-trust \
    && install -d -m 1777 /tmp/.X11-unix \
    && install -d -m 0700 -o synergia -g synergia /tmp/.cache /tmp/.config \
    && chown -R synergia:synergia /opt/synergia/integrations /opt/synergia/ms-playwright

COPY integrations/gerp-rpa/trust/lg-electronics-code-signing.pem /opt/synergia/gerp-trust/
RUN keytool -importcert -noprompt -storetype JKS -storepass changeit \
    -alias lg-electronics-gerp -file /opt/synergia/gerp-trust/lg-electronics-code-signing.pem \
    -keystore "$GERP_ITW_PUBLISHER_STORE"

COPY --chown=synergia:synergia backend/app app
COPY --chown=synergia:synergia scripts/container_entrypoint.py scripts/container_entrypoint.py
COPY --chown=synergia:synergia integrations/nfp-rpa/src /opt/synergia/integrations/nfp-rpa/src
COPY --chown=synergia:synergia integrations/gerp-rpa/src /opt/synergia/integrations/gerp-rpa/src

USER 10001:10001

ENV SYNERGIA_ENTRYPOINT_MODE=worker

ENTRYPOINT ["python", "scripts/container_entrypoint.py"]
CMD ["python", "-m", "app.gerp_worker"]
