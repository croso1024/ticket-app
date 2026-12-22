"""端點共用的 dependency。"""

from typing import Annotated

from fastapi import Depends, Request

from app.runtime import Runtime


# 必須是 async：一般的函式會交給 thread pool 執行，每個請求都多一次切換
async def get_runtime(request: Request) -> Runtime:
    return request.app.state.runtime


RuntimeDep = Annotated[Runtime, Depends(get_runtime)]
