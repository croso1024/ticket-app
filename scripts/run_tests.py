"""依序執行所有測試，並彙整結果。由 compose.test.yaml 的 tests 服務執行。

兩個服務的套件都名為 app，因此分別以獨立的程序執行。額外的參數會傳給 backend 的 pytest。
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent


def main() -> int:
    backend_arguments = sys.argv[1:]
    suites = {"backend": backend_arguments}
    if not backend_arguments:
        suites = {"payment-service": [], **suites}

    results = {}
    for name, arguments in suites.items():
        print(f"\n===== {name} =====", flush=True)
        command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *arguments]
        results[name] = subprocess.run(command, cwd=ROOT / name, check=False).returncode

    print("\n===== 結果 =====")
    for name, code in results.items():
        print(f"{name}：{'通過' if code == 0 else f'失敗（結束代碼 {code}）'}")
    return max(results.values())


if __name__ == "__main__":
    sys.exit(main())
