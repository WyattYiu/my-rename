# my-rename - CD2 / 115 media renamer
# Multi-stage slim build:
#   * venv is built in a throwaway stage (pip / python3-venv never ship);
#   * amd64 uses a pinned, checksum-verified static ffprobe (FFmpeg 7.0.2,
#     Dolby Vision + CUVA HDR Vivid frame side data) instead of the apt
#     `ffmpeg` package, whose libavfilter/libavdevice tree drags in ~250MB of
#     LLVM / mesa / ICU / flite / X11 libs that probing never uses;
#   * other architectures fall back to apt ffmpeg + MediaInfo.
# MediaInfo 26.10 is installed from MediaArea for HDR Vivid / Audio Vivid fixes.

# ---------------------------------------------------------------------------
# Stage 1: build the Python virtualenv (build-only tooling stays here).
# ---------------------------------------------------------------------------
FROM ubuntu:24.04 AS venv-builder

ENV DEBIAN_FRONTEND=noninteractive
RUN if [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then \
        sed -i 's/^Components: .*/Components: main universe restricted multiverse/' /etc/apt/sources.list.d/ubuntu.sources; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv python3-pip \
    && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/venv
COPY requirements.txt /tmp/requirements.txt
# Keep compiled .pyc: stripping them forces a full in-memory recompile on
# every container start (~25s cold boot vs ~3s), which also trips HEALTHCHECK.
# Drop pip/wheel from the shipped venv (setuptools kept for pkg_resources).
RUN /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm -rf /opt/venv/lib/python3.12/site-packages/pip \
              /opt/venv/lib/python3.12/site-packages/pip-*.dist-info \
              /opt/venv/lib/python3.12/site-packages/wheel \
              /opt/venv/lib/python3.12/site-packages/wheel-*.dist-info \
              /opt/venv/bin/pip /opt/venv/bin/pip3 /opt/venv/bin/pip3.12

# ---------------------------------------------------------------------------
# Stage 2: runtime.
# ---------------------------------------------------------------------------
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PATH=/opt/venv/bin:$PATH \
    DATA_DIR=/data \
    PORT=8099

# Runtime-only apt set: no ffmpeg here on amd64 (static ffprobe below), no
# python3-venv / python3-pip (venv is copied from the builder stage).
RUN if [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then \
        sed -i 's/^Components: .*/Components: main universe restricted multiverse/' /etc/apt/sources.list.d/ubuntu.sources; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        python3 \
        libcurl3t64-gnutls \
        libmms0 \
        tini \
        gosu \
        curl \
        ca-certificates \
        tzdata \
        xz-utils \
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

# ffprobe: pinned static build on amd64 (self-contained, no libavfilter tree);
# apt ffmpeg elsewhere. Checksum pins the exact upstream tarball so a silent
# upstream re-roll fails the build instead of shipping unverified bytes.
ARG FFPROBE_STATIC_URL=https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz
ARG FFPROBE_STATIC_SHA256=abda8d77ce8309141f83ab8edf0596834087c52467f6badf376a6a2a4c87cf67
RUN set -eux; \
    arch="${TARGETARCH:-$(dpkg --print-architecture)}"; \
    if [ "$arch" = "amd64" ]; then \
        curl -fsSL "$FFPROBE_STATIC_URL" -o /tmp/ffstatic.tar.xz; \
        echo "$FFPROBE_STATIC_SHA256  /tmp/ffstatic.tar.xz" | sha256sum -c -; \
        mkdir -p /tmp/ffstatic /usr/local/share/ffprobe; \
        tar -xJf /tmp/ffstatic.tar.xz -C /tmp/ffstatic; \
        install -m 0755 /tmp/ffstatic/ffmpeg-*-amd64-static/ffprobe /usr/local/bin/ffprobe; \
        install -m 0644 /tmp/ffstatic/ffmpeg-*-amd64-static/GPLv3.txt /usr/local/share/ffprobe/GPLv3.txt; \
        rm -rf /tmp/ffstatic /tmp/ffstatic.tar.xz; \
    else \
        apt-get update; \
        apt-get install -y --no-install-recommends ffmpeg; \
        rm -rf /var/lib/apt/lists/*; \
    fi; \
    ffprobe -version | head -1

COPY --from=venv-builder /opt/venv /opt/venv

WORKDIR /app
COPY app /app/app
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
# The entrypoint may drop to PUID/PGID (e.g. 1000:10); ensure the app tree is
# world-readable regardless of the source checkout's umask.
RUN chmod -R a+rX /app && chmod +x /usr/local/bin/entrypoint.sh

# Drop documentation / man pages / locales (C.UTF-8 is built into glibc);
# keep zoneinfo for TZ handling.
RUN rm -rf /usr/share/doc /usr/share/man /usr/share/locale /usr/share/i18n \
    && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*

VOLUME ["/data"]
EXPOSE 8099

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8099/healthz || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]
