# Edge image. Used by the `analyzer` service in docker-compose, and usable
# for the edge node itself where the host has a camera or an RTSP source.
#
# Built from requirements-cpu.txt, not requirements.txt: the latter resolves
# torch from the default index, which is the CUDA build — several GB of GPU
# kernels that a compose host will never execute. On a Jetson, build with
# `--build-arg REQUIREMENTS=requirements.txt` against an L4T base instead.
FROM python:3.12-slim

ARG REQUIREMENTS=requirements-cpu.txt

# libGL and libglib are opencv's runtime deps even in the headless wheel;
# ffmpeg gives it the demuxers for the containers analysis.py accepts.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        libgl1 \
        libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements-cpu.txt requirements.txt ./
RUN pip install --no-cache-dir -r ${REQUIREMENTS}

COPY netra_edge ./netra_edge
COPY config ./config
COPY tools ./tools

# Ultralytics writes settings and downloaded weights here. Without a writable
# HOME it falls back to a path that may not exist and fails on first model
# load rather than on build.
ENV HOME=/tmp \
    YOLO_CONFIG_DIR=/tmp/Ultralytics \
    PYTHONUNBUFFERED=1

# Fetch the detector at build time so the first analysis is not also a
# download, and so an air-gapped deployment works.
RUN python -c "from ultralytics import YOLO; YOLO('yolov8n.pt')" \
    && mkdir -p /app/models \
    && (mv yolov8n.pt /app/models/ 2>/dev/null || true)

CMD ["python", "-m", "netra_edge.analysis_worker"]
