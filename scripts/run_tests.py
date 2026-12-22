"""同時執行兩個服務的所有測試，並彙整結果。由 compose.test.yaml 的 tests 服務執行。

兩個服務的套件都名為 app，因此分別以獨立的程序執行。有額外的參數時只執行 backend，
參數傳給 pytest，例如 `python scripts/run_tests.py tests/unit`。
"""

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
PYTEST = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider"]


def main() -> int:
    arguments = sys.argv[1:]
    results = {}
    with tempfile.TemporaryFile() as output:
        payment = None
        if not arguments:
            payment = subprocess.Popen(
                PYTEST, cwd=ROOT / "payment-service", stdout=output, stderr=subprocess.STDOUT
            )
        print("===== backend =====", flush=True)
        backend = subprocess.run([*PYTEST, *arguments], cwd=ROOT / "backend", check=False)
        results["backend"] = backend.returncode
        if payment is not None:
            # 先存到檔案，避免兩邊的輸出交錯
            results["payment-service"] = payment.wait()
            output.seek(0)
            print("\n===== payment-service =====", flush=True)
            sys.stdout.buffer.write(output.read())

    print("\n===== 結果 =====")
    for name, code in results.items():
        print(f"{name}：{'通過' if code == 0 else f'失敗（結束代碼 {code}）'}")
    # 被訊號終止時結束代碼為負數，因此不可用 max()
    return 1 if any(results.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
