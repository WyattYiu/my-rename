# my-rename - CD2 / 115 media renamer
# Multi-stage slim build:
#   * venv is built in a throwaway stage (pip / python3-venv never ship);
#   * amd64 uses a pinned, checksum-verified static ffprobe (FFmpeg 7.0.2,
#     Dolby Vision + CUVA HDR Vivid frame side data) instead of the apt
#     `ffmpeg` package, whose libavfilter/libavdevice tree drags in ~250MB of
#     LLVM / mesa / ICU / flite / X11 libs that probing never uses;
#   * other architectures fall back to apt ffmpeg + MediaInfo.
# MediaInfo 26.10 is installed from MediaArea for HDR Vivid / Audio Vivid fixes.

# Optional apt mirror override: pass --build-arg APT_MIRROR=mirrors.aliyun.com
# when the default archive is unreachable from the build network.
ARG APT_MIRROR=archive.ubuntu.com

# ---------------------------------------------------------------------------
# Stage 1: build the Python virtualenv (build-only tooling stays here).
# ---------------------------------------------------------------------------
FROM ubuntu:24.04 AS venv-builder

ARG APT_MIRROR
ENV DEBIAN_FRONTEND=noninteractive
RUN sed -i "s|http://archive.ubuntu.com|http://${APT_MIRROR}|g; s|http://security.ubuntu.com|http://${APT_MIRROR}|g" /etc/apt/sources.list.d/ubuntu.sources \
    && if [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then \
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
# Stage 2: build a minimal ffprobe for amd64.
#
# Full demuxer/decoder coverage (same HDR side-data precision as the apt
# build: Dolby Vision RPU / HDR10+ SEI / mastering display all live in
# avcodec/avformat), but no avdevice/avfilter/encoders/muxers and no external
# libs — exactly the parts that dragged in LLVM / mesa / ICU / flite / X11.
# Version is pinned to 6.1.1, the same major the apt image used, so probing
# behavior matches pre-slim releases. gnutls keeps https direct links working.
# ---------------------------------------------------------------------------
FROM ubuntu:24.04 AS ffprobe-builder

ARG APT_MIRROR
ENV DEBIAN_FRONTEND=noninteractive
RUN sed -i "s|http://archive.ubuntu.com|http://${APT_MIRROR}|g; s|http://security.ubuntu.com|http://${APT_MIRROR}|g" /etc/apt/sources.list.d/ubuntu.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential pkg-config nasm xz-utils curl ca-certificates \
        libgnutls28-dev libz-dev \
    && rm -rf /var/lib/apt/lists/*

ARG FFMPEG_VERSION=6.1.1
ARG FFMPEG_SHA256=8684f4b00f94b85461884c3719382f1261f0d9eb3d59640a1f4ac0873616f968
RUN set -eux; \
    curl -fsSL "https://ffmpeg.org/releases/ffmpeg-${FFMPEG_VERSION}.tar.xz" -o /tmp/ffmpeg.tar.xz; \
    echo "${FFMPEG_SHA256}  /tmp/ffmpeg.tar.xz" | sha256sum -c -; \
    mkdir -p /tmp/ffsrc; \
    tar -xJf /tmp/ffmpeg.tar.xz -C /tmp/ffsrc --strip-components=1; \
    cd /tmp/ffsrc; \
    ./configure \
        --disable-ffmpeg --disable-ffplay --enable-ffprobe \
        --disable-doc --disable-debug \
        --disable-static --enable-shared \
        --disable-autodetect --enable-gnutls --enable-zlib \
        --disable-avdevice --disable-avfilter --disable-postproc \
        --disable-encoders --disable-muxers \
        --extra-cflags="-Os" \
    && make -j"$(nproc)" ffprobe \
    && make install-progs install-libs \
    && ldconfig; \
    ffprobe -version | head -1; \
    rm -rf /tmp/ffsrc /tmp/ffmpeg.tar.xz

# ---------------------------------------------------------------------------
# Stage 3: runtime.
# ---------------------------------------------------------------------------
FROM ubuntu:24.04

ARG APT_MIRROR
ARG TARGETARCH
ARG MEDIAINFO_VERSION=26.10

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    PATH=/opt/venv/bin:$PATH \
    DATA_DIR=/data \
    PORT=8099

# Runtime-only apt set: no ffmpeg on amd64 (minimal ffprobe built in stage 2);
# no python3-venv / python3-pip (venv is copied from the builder stage).
RUN sed -i "s|http://archive.ubuntu.com|http://${APT_MIRROR}|g; s|http://security.ubuntu.com|http://${APT_MIRROR}|g" /etc/apt/sources.list.d/ubuntu.sources \
    && if [ -f /etc/apt/sources.list.d/ubuntu.sources ]; then \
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

# ffprobe: minimal self-built 6.1.1 on amd64 (see builder stage); apt ffmpeg
# on other architectures.
COPY --from=ffprobe-builder /usr/local/bin/ffprobe /usr/local/bin/ffprobe
COPY --from=ffprobe-builder /usr/local/lib/ /usr/local/lib/
RUN set -eux; \
    arch="${TARGETARCH:-$(dpkg --print-architecture)}"; \
    if [ "$arch" = "amd64" ]; then \
        ldconfig; \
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
