from pathlib import Path

import pytest

from app.core.errors import ErrorCode

REPO_ROOT = Path(__file__).parents[3]


@pytest.mark.parametrize("code", ErrorCode, ids=lambda code: code.code)
def test_every_code_is_documented(code):
    documents = "".join(
        (REPO_ROOT / name).read_text(encoding="utf-8") for name in ("DESIGN.md", "docs/API.md")
    )
    assert f"`{code.code}`" in documents


def test_codes_are_unique():
    # Enum 的值完全相同時會成為別名，不會出現在列舉結果中
    assert len({code.code for code in ErrorCode}) == len(ErrorCode.__members__)
