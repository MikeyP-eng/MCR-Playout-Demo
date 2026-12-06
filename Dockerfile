# One image for all of our own services (automation, engine stand-in, stitcher, monitor, mediagen).
FROM ubuntu:24.04
ARG TARGETARCH
ARG TSDUCK_VERSION=3.45-4798
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PYTHONPATH=/app
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg python3 python3-pip python3-numpy python3-pil \
      curl ca-certificates fonts-dejavu-core sqlite3 \
 && rm -rf /var/lib/apt/lists/*
# TSDuck (transport stream toolkit) from its official GitHub release, amd64 or arm64.
RUN curl -fsSL -o /tmp/tsduck.deb \
      "https://github.com/tsduck/tsduck/releases/download/v${TSDUCK_VERSION}/tsduck_${TSDUCK_VERSION}.ubuntu24_${TARGETARCH:-amd64}.deb" \
 && apt-get update && apt-get install -y --no-install-recommends /tmp/tsduck.deb \
 && rm -rf /var/lib/apt/lists/* /tmp/tsduck.deb
COPY requirements.txt /tmp/requirements.txt
RUN pip3 install --break-system-packages --no-cache-dir -r /tmp/requirements.txt
COPY services /app/services
COPY tests /app/tests
WORKDIR /app
