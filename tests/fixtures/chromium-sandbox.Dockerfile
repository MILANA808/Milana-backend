FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app

RUN mkdir -p /ms-playwright && chmod 755 /ms-playwright \
    && python -m pip install --no-cache-dir playwright==1.61.0 \
    && python -m playwright install --with-deps chromium \
    && adduser --disabled-password --gecos "" --uid 10001 browser

COPY tests/test_chromium_linux_sandbox.py /app/test_chromium_linux_sandbox.py
ENV HOME=/home/browser
ENV PYTHONUNBUFFERED=1

USER browser
CMD ["python", "/app/test_chromium_linux_sandbox.py"]
