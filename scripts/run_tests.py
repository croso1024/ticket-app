"""同時執行兩個服務與前端的所有測試，並彙整結果。由 compose.test.yaml 的 tests 服務執行。

兩個服務的套件都名為 app，因此分別以獨立的程序執行。有額外的參數時只執行 backend，
參數傳給 pytest，例如 `python scripts/run_tests.py tests/unit`。
"""

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
PYTEST = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider"]
# 前端的型別檢查也視為測試。映像檔內沒有 npm，因此直接執行各工具
FRONTEND = (
    "node node_modules/typescript/bin/tsc --noEmit && "
    "node node_modules/eslint/bin/eslint.js . --max-warnings 0 && "
    "node node_modules/vitest/vitest.mjs run"
)
# 與 backend 同時執行的測試：名稱、指令、資料夾
OTHERS = [
    ("payment-service", PYTEST, ROOT / "payment-service"),
    ("frontend", ["sh", "-c", FRONTEND], ROOT / "frontend"),
]


def main() -> int:
    arguments = sys.argv[1:]
    results = {}
    running = []
    for name, command, folder in [] if arguments else OTHERS:
        # 先存到檔案，避免各項的輸出交錯
        output = tempfile.TemporaryFile()  # noqa: SIM115 - 於最後讀取
        process = subprocess.Popen(command, cwd=folder, stdout=output, stderr=subprocess.STDOUT)
        running.append((name, process, output))

    print("===== backend =====", flush=True)
    backend = subprocess.run([*PYTEST, *arguments], cwd=ROOT / "backend", check=False)
    results["backend"] = backend.returncode
    for name, process, output in running:
        results[name] = process.wait()
        print(f"\n===== {name} =====", flush=True)
        output.seek(0)
        sys.stdout.buffer.write(output.read())
        sys.stdout.flush()
        output.close()

    print("\n===== 結果 =====")
    for name, code in results.items():
        print(f"{name}：{'通過' if code == 0 else f'失敗（結束代碼 {code}）'}")
    # 被訊號終止時結束代碼為負數，因此不可用 max()
    return 1 if any(results.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
