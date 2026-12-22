"""部署設定中不易由執行結果發現的問題。"""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parents[3]


@pytest.mark.parametrize("service", ["backend", "payment-service"])
def test_copied_files_are_readable_by_the_container_user(service):
    """COPY 會保留主機上的權限。以 umask 077 取得的程式碼，非 root 的使用者無法讀取。"""
    dockerfile = (REPO_ROOT / service / "Dockerfile").read_text(encoding="utf-8")
    as_root, _, _ = dockerfile.partition("\nUSER ")
    # 必須在最後一個 COPY 之後、切換使用者之前
    assert as_root.rfind("\nRUN chmod -R a+rX /service\n") > as_root.rfind("\nCOPY ") > 0


def test_only_the_gateway_is_published_and_only_to_this_machine():
    """測試帳號的密碼是公開的預設值，因此預設不可讓其他裝置連線。"""
    compose = (REPO_ROOT / "compose.yaml").read_text(encoding="utf-8")
    published = re.findall(r"^ +ports:\n((?: +- .*\n)+)", compose, flags=re.MULTILINE)
    assert [ports.strip() for ports in published] == [
        '- "${GATEWAY_BIND_ADDRESS:-127.0.0.1}:${GATEWAY_PORT:-8080}:80"'
    ]
