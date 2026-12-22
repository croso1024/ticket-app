import pytest

from app.outcome import payment_remainder, payment_status


@pytest.mark.parametrize(
    ("payment_id", "remainder", "status"),
    [(16, 2, "failed"), (143, 9, "failed"), (287, 10, "succeeded"), (9001, 74, "succeeded")],
)
def test_design_vectors(payment_id, remainder, status):
    assert payment_remainder(payment_id) == remainder
    assert payment_status(payment_id, failure_rate=10) == status


def test_failure_rate_zero_never_fails():
    assert {payment_status(i, 0) for i in range(1, 2001)} == {"succeeded"}


def test_failure_rate_hundred_always_fails():
    assert {payment_status(i, 100) for i in range(1, 2001)} == {"failed"}
