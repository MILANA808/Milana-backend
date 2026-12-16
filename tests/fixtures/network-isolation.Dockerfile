FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive
WORKDIR /app

# Keep the browser runtime isolated from the application's broad dependency set.
RUN python -m pip install --no-cache-dir playwright==1.61.0 \
    && python -m playwright install --with-deps chromium

COPY tests /app/tests
ENV PYTHONPATH=/app

CMD ["python", "-m", "unittest", "tests.test_chromium_network_isolation", "tests.test_chromium_dns_rebinding", "-v"]
