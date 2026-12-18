# Packs the assistant and LaneSure's data into one container for Render,
# Google Cloud Run, or any container host.
FROM python:3.12-slim
WORKDIR /srv
COPY app/requirements.txt app/requirements.txt
RUN pip install --no-cache-dir -r app/requirements.txt
COPY . .
# Scans, images and audio are read once at build time and cached under
# app/cache/, so no OCR engine is needed in the image. If you switch to runtime
# OCR, add:  RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr
#
# Set your keys as secrets / environment variables on your host, NEVER in this file.
ENV LLM_CHAIN="https://api.groq.com/openai/v1|openai/gpt-oss-20b|GROQ_API_KEY,https://openrouter.ai/api/v1|meta-llama/llama-3.3-70b-instruct:free|OPENROUTER_API_KEY,http://localhost:11434/v1|qwen2.5:3b|NONE"
# Cloud Run / Render inject PORT; the app honours it (defaults to 8000 locally).
CMD ["python", "app/app.py"]
