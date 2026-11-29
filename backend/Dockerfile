# 백엔드: FastAPI + 크롤링 워커(Playwright Chromium)
# 빌드 컨텍스트는 저장소 루트다 (docker-compose.yml 참고).
FROM python:3.11-slim

ENV PYTHONUTF8=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

COPY backend/requirements.docker.txt /tmp/requirements.txt
# libatomic1: Playwright 드라이버(Node)가 slim 이미지에서 실행되는 데 필요하다.
# ffmpeg: yt-dlp가 영상·음성 스트림을 mp4로 병합하는 데 필요하다(PATH에서 찾는다).
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 ffmpeg \
    && pip install -r /tmp/requirements.txt \
    && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/* /tmp/requirements.txt

# PROJECT_ROOT(/app) 기준 경로 구조를 로컬과 같게 유지한다: /app/backend/app, /app/data
COPY backend/app /app/backend/app
COPY backend/workers /app/backend/workers

RUN useradd --create-home --uid 10001 app \
    && mkdir -p /app/data/raw /app/data/captures /app/data/videos \
    && chown -R app:app /app/data
USER app

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"

# SSE 이벤트와 작업 잠금이 프로세스 메모리에 있으므로 워커는 반드시 1개다.
CMD ["python", "-m", "uvicorn", "app.main:app", "--app-dir", "backend", \
     "--host", "0.0.0.0", "--port", "8000", "--workers", "1", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
