FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive
WORKDIR /app

# Keep the browser runtime isolated from the application's broad dependency set.
RUN python -m pip install --no-cache-dir playwright==1.61.0 "cryptography>=42.0.0" \
    && python -m playwright install --with-deps chromium

COPY tests /app/tests
COPY app /app/app
COPY security_poc /app/security_poc
ENV PYTHONPATH=/app
ENV AKSI_RUN_CHROMIUM_PROXY_TESTS=1
ENV AKSI_NETWORK_ISOLATION_REQUIRED=1

CMD ["python", "-m", "unittest", "tests.test_chromium_proxy_contract", "tests.test_chromium_dns_rebinding", "tests.test_chromium_network_isolation", "tests.test_chromium_pinned_egress", "-v"]
