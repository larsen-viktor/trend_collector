"""Запускает все тесты по очереди и печатает итог. Из папки TrendCollector:  python tests\\run_all.py"""
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
# Принудительно UTF-8 для дочерних процессов: на Windows консоль часто в cp1251/cp866,
# и русский текст итоговой строки иначе не читается.
ENV = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}

tests = sorted(HERE.glob("test_*.py"))
print(f"Найдено тестов: {len(tests)}: " + ", ".join(t.name for t in tests) + "\n")
results = []
for test in tests:
    proc = subprocess.run([sys.executable, str(test)], cwd=ROOT, capture_output=True, env=ENV)
    out = proc.stdout.decode("utf-8", errors="replace")
    err = proc.stderr.decode("utf-8", errors="replace")
    summary = next((line for line in reversed(out.splitlines()) if line.startswith("Проверок")), "нет итоговой строки")
    ok = proc.returncode == 0
    results.append(ok)
    print(f"{'OK    ' if ok else 'ОШИБКА'} {test.name}: {summary}")
    if not ok:
        print(out[-2500:])
        print(err[-2500:])
print("\nВсе тесты пройдены" if all(results) else "\nЕСТЬ ОШИБКИ")
sys.exit(0 if all(results) else 1)
