FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY youtube_uploader/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY youtube_uploader/ ./

ENV PORT=5000
EXPOSE 5000

CMD ["python", "app.py"]
