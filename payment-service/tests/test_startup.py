"""以真正的子程序確認啟動時的檢查。"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SERVICE_ROOT = Path(__file__).parent.parent


@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        ({}, ["PAYMENT_CALLBACK_URL 為必填", "PAYMENT_CALLBACK_SECRET 為必填"]),
        (
            {
                "PAYMENT_CALLBACK_URL": "http://gateway/callback",
                "PAYMENT_CALLBACK_SECRET": "very-secret-key",
                "PAYMENT_LOG_DATABASE_URL": "postgresql://logger:db-password@db/ticket",
                "PAYMENT_FAILURE_RATE": "101",
                "PAYMENT_CALLBACK_DELAY_MIN_MS": "3000",
            },
            ["PAYMENT_FAILURE_RATE 必須是 0～100 的整數", "不可大於"],
        ),
    ],
)
def test_invalid_environment_refuses_to_start(environ, expected):
    inherited = {key: value for key, value in os.environ.items() if not key.startswith("PAYMENT_")}
    result = subprocess.run(
        [sys.executable, "-m", "app"],
        cwd=SERVICE_ROOT,
        env=inherited | {"PYTHONIOENCODING": "utf-8"} | environ,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 1
    for message in expected:
        assert message in result.stderr
    assert "very-secret-key" not in result.stdout + result.stderr
    assert "db-password" not in result.stdout + result.stderr
