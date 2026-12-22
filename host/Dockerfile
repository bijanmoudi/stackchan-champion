FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libopus0 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements-vision.txt ./
RUN pip install --no-cache-dir -r requirements-vision.txt
COPY champion ./champion
COPY static ./static
RUN useradd --create-home --uid 10001 champion && mkdir -p /data && chown champion:champion /data
USER champion
ENV CHAMPION_AUDIO_DIR=/data/audio
EXPOSE 8765
CMD ["python", "-m", "champion", "--host", "0.0.0.0"]
