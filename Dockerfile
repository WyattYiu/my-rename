# my-rename - CD2 / 115 media renamer
# Ubuntu 24.04 base; MediaInfo 26.10 is installed from MediaArea below.
# FFmpeg 6.1 provides Dolby Vision + CUVA HDR Vivid frame side data.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PATH=/opt/venv/bin:$PATH \
    DATA_DIR=/data \
    PORT=8099

# The official Ubuntu image enables universe, but make it explicit for older
# derivatives and mirror rebuilds.
RUN if [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then \
        sed -i 's/^Components: .*/Components: main universe restricted multiverse/' /etc/apt/sources.list.d/ubuntu.sources; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        python3 \
        python3-venv \
        python3-pip \
        ffmpeg \
        libcurl3t64-gnutls \
        libmms0 \
        tini \
        gosu \
        curl \
        ca-certificates \
        tzdata \
    && rm -rf /var/lib/apt/lists/*

ARG TARGETARCH
ARG MEDIAINFO_VERSION=26.10
# Precision first: Ubuntu 24.04 ships MediaInfo 24.01; install the current
# MediaInfo CLI + libs from MediaArea for HDR Vivid / Audio Vivid fixes.
RUN set -eux; \
    arch="${TARGETARCH:-$(dpkg --print-architecture)}"; \
    if [ "$arch" = "amd64" ] || [ "$arch" = "arm64" ]; then \
        curl -fsSL "https://mediaarea.net/download/binary/libzen0/0.4.41/libzen0v5_0.4.41-1_${arch}.Ubuntu_24.04.deb" -o /tmp/libzen.deb; \
        curl -fsSL "https://mediaarea.net/download/binary/libmediainfo0/${MEDIAINFO_VERSION}/libmediainfo0v5_${MEDIAINFO_VERSION}-1_${arch}.Ubuntu_24.04.deb" -o /tmp/libmediainfo.deb; \
        curl -fsSL "https://mediaarea.net/download/binary/mediainfo/${MEDIAINFO_VERSION}/mediainfo_${MEDIAINFO_VERSION}-1_${arch}.Ubuntu_24.04.deb" -o /tmp/mediainfo.deb; \
        dpkg -i /tmp/libzen.deb /tmp/libmediainfo.deb /tmp/mediainfo.deb; \
        rm -f /tmp/libzen.deb /tmp/libmediainfo.deb /tmp/mediainfo.deb; \
    else \
        apt-get update; \
        apt-get install -y --no-install-recommends mediainfo; \
        rm -rf /var/lib/apt/lists/*; \
    fi; \
    mediainfo --Version

RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --upgrade pip

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN /opt/venv/bin/pip install --no-cache-dir -r /app/requirements.txt

COPY app /app/app
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
# The entrypoint may drop to PUID/PGID (e.g. 1000:10); ensure the app tree is
# world-readable regardless of the source checkout's umask.
RUN chmod -R a+rX /app && chmod +x /usr/local/bin/entrypoint.sh

VOLUME ["/data"]
EXPOSE 8099

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8099/healthz || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]
