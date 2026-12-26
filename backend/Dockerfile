FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr tesseract-ocr-eng tesseract-ocr-ben libglib2.0-0 curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
RUN useradd -m app && mkdir -p /data/storage /data/models && chown -R app /data /app
USER app
ENV FASTEMBED_CACHE_PATH=/data/models
EXPOSE 8000
CMD ["gunicorn","config.wsgi:application","-b","0.0.0.0:8000","--workers","3","--timeout","120"]
