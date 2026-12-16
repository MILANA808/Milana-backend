FROM mcr.microsoft.com/playwright/python:v1.66.0-noble

WORKDIR /app

# The official versioned image already contains matching Chromium binaries
# and browser OS dependencies. Install the matching Python package explicitly.
RUN python -m pip install --no-cache-dir playwright==1.66.0 "cryptography>=42.0.0"

COPY tests /app/tests
ENV PYTHONPATH=/app
ENV AKSI_RUN_CHROMIUM_PROXY_TESTS=1
ENV AKSI_NETWORK_ISOLATION_REQUIRED=1

CMD ["python", "-m", "unittest", "tests.test_chromium_proxy_contract", "tests.test_chromium_dns_rebinding", "tests.test_chromium_network_isolation", "-v"]
