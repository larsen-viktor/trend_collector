"""Общие помощники для тестов: загрузка v20, подсчёт проверок, локальный HTTP-сервер."""
import http.server
import importlib.util
import socketserver
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def load_v20():
    for path in (ROOT / "trend_collector_v20.py", ROOT.parent / "trend_collector_v20.py"):
        if path.exists():
            spec = importlib.util.spec_from_file_location("v20", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    raise SystemExit("trend_collector_v20.py не найден: положи его рядом с common.py")


class Checker:
    def __init__(self):
        self.checked = 0
        self.failed = 0

    def check(self, name, got, expected):
        self.checked += 1
        if got != expected:
            self.failed += 1
            print(f"  ОШИБКА {name}:\n    получено:  {str(got)[:300]}\n    ожидалось: {str(expected)[:300]}")

    def finish(self):
        print(f"\nПроверок: {self.checked}, ошибок: {self.failed}")
        sys.exit(1 if self.failed else 0)


def no_sleep():
    """Отключает паузы time.sleep в тестах (повторы запросов и паузы между запросами)."""
    time.sleep = lambda seconds: None


def serve(routes):
    """Локальный сервер. routes: путь -> (код, тип содержимого, тело bytes). Возвращает (адрес, остановка)."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            code, ctype, body = routes.get(self.path, (404, "text/plain", b"not found"))
            self.send_response(code)
            if ctype:
                self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(body)

    class Server(socketserver.TCPServer):
        allow_reuse_address = True

    server = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}", server.shutdown
