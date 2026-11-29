def test_public_identity_does_not_disclose_resonance_seed_or_claim_signature():
    from fastapi.testclient import TestClient
    import main

    response = TestClient(main.app).get("/api/identity")
    assert response.status_code == 200
    body = response.json()
    assert "seed" not in body
    assert "sample_sig" not in body
    assert "signature" not in body
    from app.core.resonance import identity_block
    block = identity_block()
    assert "seed" not in block
    assert "not a digital signature" in block.get("resonance", "")


def test_cors_is_allowlisted_and_credentials_are_disabled():
    from fastapi.testclient import TestClient
    import main

    client = TestClient(main.app)
    allowed = client.options(
        "/health",
        headers={
            "Origin": "https://milana808.github.io",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed.headers.get("access-control-allow-origin") == "https://milana808.github.io"
    assert allowed.headers.get("access-control-allow-credentials") != "true"

    blocked = client.options(
        "/health",
        headers={
            "Origin": "https://attacker.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert "access-control-allow-origin" not in blocked.headers
