FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# baixa o modelo de transcrição já na construção, pra não demorar no primeiro corte
ENV WHISPER_MODEL=tiny
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('tiny', device='cpu', compute_type='int8')"
COPY . .
ENV PORT=8000
# 1 processo com várias threads: os trabalhos de corte ficam na memória desse processo
CMD gunicorn -w 1 --threads 8 -t 1800 -b 0.0.0.0:$PORT server:app
