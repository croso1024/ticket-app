import pytest

from app.modules.payments.signature import is_valid_signature

# docs/API.md「金流回呼的簽章」的測試向量，payment-service 的測試也包含同一份
BODY = (
    b'{"payment_id":9001,"status":"succeeded","amount":10080,'
    b'"request_id":"9f2c41d87b3e4a5f8c6d1e2f3a4b5c6d"}'
)
SIGNATURE = "sha256=d932ad3d6e418243cf94156a203787cfe8813a8d3f188fe86edf7761c08aa0c6"


def test_documented_vector():
    assert len(BODY) == 103
    assert is_valid_signature(BODY, SIGNATURE, "test-secret")


@pytest.mark.parametrize(
    ("body", "signature", "secret"),
    [
        (BODY + b"\n", SIGNATURE, "test-secret"),
        (BODY, SIGNATURE, "another-secret"),
        (BODY, SIGNATURE.upper(), "test-secret"),
        (BODY, SIGNATURE.removeprefix("sha256="), "test-secret"),
        (BODY, SIGNATURE[:-1], "test-secret"),
        (BODY, "sha256=", "test-secret"),
        (BODY, "", "test-secret"),
        (BODY, "é", "test-secret"),
        (BODY, None, "test-secret"),
    ],
)
def test_anything_else_is_rejected(body, signature, secret):
    assert not is_valid_signature(body, signature, secret)
