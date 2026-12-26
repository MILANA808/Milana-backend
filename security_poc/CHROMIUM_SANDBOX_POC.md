# Chromium non-root sandbox PoC

Status: disposable CI experiment; not production configuration.

## Why

The current shared browser launcher uses Playwright Chromium's `--no-sandbox` argument, while the production Docker image does not declare a non-root `USER`. This PoC tests whether Chromium can launch under a dedicated UID with its Linux sandbox enabled, without adding capabilities or network access.

## Test design

- Dedicated UID/GID 10001; test fails if effective UID is root.
- Playwright 1.61.0 and the matching installed Chromium.
- Chromium launched with Playwright's default `--no-sandbox` argument explicitly removed via `ignore_default_args=["--no-sandbox"]`.
- Opens `chrome://sandbox` and requires the diagnostics to report Seccomp-BPF sandbox enabled.
- Container runs with `--network none`, `--cap-drop=ALL`, and `no-new-privileges`; Docker's default seccomp profile is retained.
- No external host is contacted; no production service or Render resource is touched.

## Interpretation

A green run proves only that this pinned CI image/runtime can start Chromium as UID 10001 and that Chromium's own diagnostics report sandboxing enabled under this container configuration.

A red run is useful evidence that the current container/kernel/seccomp combination does not support the proposed configuration. Do not respond by adding `--no-sandbox`, `SYS_ADMIN`, or `seccomp=unconfined` to make the test green.

Even a green run does not prove Render's production kernel/runtime supports the same sandbox features. A separate deployment-equivalent validation is still required before changing `app/browser_runtime.py` or the production Dockerfile.

## Reproduction

```sh
docker build -f tests/fixtures/chromium-sandbox.Dockerfile -t aksi-chromium-sandbox-poc:test .
docker run --rm --init --network none --cap-drop=ALL \
  --security-opt=no-new-privileges aksi-chromium-sandbox-poc:test
```

The workflow is `.github/workflows/chromium-nonroot-sandbox-poc.yml`.
