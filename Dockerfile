FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    RVM_ENV=prod \
    ENABLE_DOCS=true \
    SERVER_HOST=0.0.0.0

WORKDIR /app

# Minimal OS libraries required by OpenCV / Ultralytics
RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 \
    libxcb1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install CPU-only PyTorch first so the image stays compact on any laptop
RUN pip install --upgrade pip \
    && pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu

COPY requirements-docker.txt .
RUN pip install -r requirements-docker.txt \
    && pip uninstall -y opencv-python 2>/dev/null || true \
    && pip install --no-deps --force-reinstall opencv-python-headless

# Copy application code, model, and frontend assets
COPY server.py .
COPY best.pt .
COPY app ./app
COPY static ./static

RUN mkdir -p uploads results logs/snapshots

EXPOSE 8000

CMD ["python", "server.py"]
