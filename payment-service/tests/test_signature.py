from app.signature import SIGNATURE_HEADER, sign


def test_api_document_vector():
    body = (
        b'{"payment_id":9001,"status":"succeeded","amount":10080,'
        b'"request_id":"9f2c41d87b3e4a5f8c6d1e2f3a4b5c6d"}'
    )
    assert len(body) == 103
    assert SIGNATURE_HEADER == "X-Payment-Signature"
    assert sign(body, "test-secret") == (
        "sha256=d932ad3d6e418243cf94156a203787cfe8813a8d3f188fe86edf7761c08aa0c6"
    )
