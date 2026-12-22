"""部署設定中不易由執行結果發現的問題。"""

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
