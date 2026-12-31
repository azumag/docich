"""tests/conftest.py の _thread_leak_watchdog がリークを warnings summary へ
出すことを固定する。docich#8403: xdist ワーカー同居テストの連鎖失敗を
shard 考古学なしで特定できるようにする診断の土台。"""
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_watchdog_reports_leaked_thread(tmp_path):
    demo = tmp_path / "test_leak_demo.py"
    demo.write_text(textwrap.dedent("""
        import threading
        import time


        def test_intentionally_leaks():
            t = threading.Thread(target=time.sleep, args=(30,), name="demo-leak", daemon=True)
            t.start()


        def test_clean():
            assert True
    """), encoding="utf-8")
    # xdist では別ワーカーの shard 集計が tests/ を走査するため、一時ファイルを
    # tests/ へ置くと集計対象の出現・消失競合になる。現行 conftest を tmp へ
    # コピーすれば同じ watchdog 実装を、リポジトリの tests/ を汚染せず実行できる。
    (tmp_path / "conftest.py").write_text(
        (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8"), encoding="utf-8"
    )
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", str(demo.name), "-q", "-p", "no:cacheprovider"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
    )
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0, output[-2000:]
    assert "thread leak" in output, output[-2000:]
    assert "demo-leak" in output
    # クリーンなテストには警告が出ないこと (警告1件のみ)。
    assert output.count("thread leak") == 1
