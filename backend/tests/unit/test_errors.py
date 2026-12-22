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


def test_code_can_be_restored_from_its_name():
    for code in ErrorCode:
        assert ErrorCode.from_code(code.code) is code
    with pytest.raises(ValueError, match="no_such_code"):
        ErrorCode.from_code("no_such_code")


def test_codes_are_unique():
    # Enum 的值完全相同時會成為別名，不會出現在列舉結果中
    assert len({code.code for code in ErrorCode}) == len(ErrorCode.__members__)
