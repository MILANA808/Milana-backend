import pytest

from app.core.jcs import canonicalize_jcs, parse_and_canonicalize, parse_json_strict


def test_jcs_sorts_keys_and_preserves_array_order():
    assert canonicalize_jcs({"z": 1, "a": [2, 1]}) == b'{"a":[2,1],"z":1}'


def test_jcs_uses_ecmascript_number_serialization():
    assert canonicalize_jcs(-0.0) == b"0"
    assert canonicalize_jcs(1e-6) == b"0.000001"
    assert canonicalize_jcs(1e-7) == b"1e-7"
    assert canonicalize_jcs(1e21) == b"1e+21"


@pytest.mark.parametrize(
    "payload",
    ['{"a":1,"a":2}', '{"a":1,"\\u0061":2}', '{"n":NaN}', '{"n":Infinity}'],
)
def test_strict_parser_rejects_duplicate_members_and_non_json_constants(payload):
    with pytest.raises(ValueError):
        parse_json_strict(payload)


def test_parse_and_canonicalize_returns_utf8_bytes():
    assert parse_and_canonicalize('{"z":"Привет","a":true}') == (
        '{"a":true,"z":"Привет"}'.encode("utf-8")
    )


def test_shared_jcs_vectors_match_javascript_contract():
    import json
    from pathlib import Path

    vectors = json.loads(
        (Path(__file__).parent / "fixtures" / "aksi-jcs-vectors.json").read_text(
            encoding="utf-8"
        )
    )
    for vector in vectors:
        assert canonicalize_jcs(vector["input"]).decode("utf-8") == vector["canonical"]
