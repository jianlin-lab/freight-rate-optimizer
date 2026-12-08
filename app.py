"""本机运输决策服务，python app.py 或双击Windows可执行程序。"""
import argparse
import json
import os
import sys
import threading
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from core import RateBook, compare, parse_text, batch_compare
from reports import csv_report, html_report, docx_report, batch_csv

ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))


class State:
    def __init__(self):
        self.lock = threading.RLock()
        self.book = RateBook((ROOT / 'data' / 'FreightRates.csv').read_bytes())
        self.results = {}

    def store(self, result, batch=False):
        identifier = uuid.uuid4().hex
        with self.lock:
            self.results[identifier] = (result, batch)
            while len(self.results) > 64:
                self.results.pop(next(iter(self.results)))
        return identifier


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, data, status=200, mime='application/json; charset=utf-8', filename=None):
        if isinstance(data, (dict, list)):
            data = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-store')
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def trusted(self):
        expected = f'127.0.0.1:{self.server.server_port}'
        return self.headers.get('Host') == expected and self.headers.get('Origin', f'http://{expected}') == f'http://{expected}'

    def do_GET(self):
        if not self.trusted():
            return self.respond({'error': '只允许本机访问'}, 403)
        path = urlparse(self.path)
        if path.path == '/':
            return self.respond((ROOT / 'web' / 'index.html').read_bytes(), mime='text/html; charset=utf-8')
        if path.path == '/api/info':
            with self.server.state.lock:
                info = self.server.state.book.info()
            return self.respond(info)
        if path.path == '/health':
            return self.respond({'status': 'ok', 'version': '1.0.0'})
        if path.path == '/api/orders-template':
            return self.respond((ROOT / 'data' / 'orders_example.csv').read_bytes(), mime='text/csv; charset=utf-8', filename='orders_example.csv')
        if path.path == '/api/export':
            args = parse_qs(path.query)
            key = args.get('id', [''])[0]
            fmt = args.get('format', ['html'])[0]
            with self.server.state.lock:
                stored = self.server.state.results.get(key)
            if stored is None:
                return self.respond({'error': '结果已过期，请重新分析'}, 404)
            result, batch = stored
            if batch and fmt == 'csv':
                return self.respond(batch_csv(result), mime='text/csv; charset=utf-8', filename='batch_report.csv')
            if not batch and fmt in ('html', 'csv', 'docx', 'json'):
                fn, mime = {'html': (html_report, 'text/html; charset=utf-8'), 'csv': (csv_report, 'text/csv; charset=utf-8'),
                            'docx': (docx_report, 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
                            'json': (lambda x: json.dumps(x, ensure_ascii=False, indent=2).encode('utf-8'), 'application/json; charset=utf-8')}[fmt]
                return self.respond(fn(result), mime=mime, filename='transport_report.' + fmt)
            return self.respond({'error': '不支持此导出格式'}, 400)
        return self.respond({'error': '不存在的地址'}, 404)

    def do_POST(self):
        if not self.trusted():
            return self.respond({'error': '只允许本机访问'}, 403)
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if size <= 0 or size > 12 * 1024 * 1024:
                raise ValueError('请求为空或超过12MB')
            data = json.loads(self.rfile.read(size).decode('utf-8'))
            if not isinstance(data, dict):
                raise ValueError('请求应为对象')
            path = urlparse(self.path).path
            state = self.server.state
            with state.lock:
                book = state.book
            if path == '/api/parse':
                return self.respond({'order': parse_text(data.get('text'))})
            if path == '/api/compare':
                result = compare(book, data)
                result['id'] = state.store(result)
                return self.respond(result)
            if path == '/api/batch':
                if not isinstance(data.get('content'), str):
                    raise ValueError('请选择CSV订单文件')
                result = batch_compare(book, data['content'])
                result['id'] = state.store(result, True)
                return self.respond(result)
            if path == '/api/rates':
                if data.get('reset') is True:
                    new = RateBook((ROOT / 'data' / 'FreightRates.csv').read_bytes())
                else:
                    if not isinstance(data.get('content'), str):
                        raise ValueError('请选择费率CSV文件')
                    new = RateBook(data['content'], str(data.get('name', '导入报价.csv')))
                with state.lock:
                    state.book = new
                return self.respond(new.info())
            return self.respond({'error': '不存在的接口'}, 404)
        except (ValueError, UnicodeError, TypeError, KeyError) as exc:
            return self.respond({'error': str(exc)}, 400)
        except Exception:
            return self.respond({'error': '处理失败，请核对文件后重试'}, 500)


def run():
    parser = argparse.ArgumentParser(description='物流运输方案比价与优化智能体')
    parser.add_argument('--port', type=int, default=18876)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    server = None
    for port in (args.port, 0):
        try:
            server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
            break
        except OSError:
            continue
    if server is None:
        raise RuntimeError('无法启动本机服务')
    server.state = State()
    server.daemon_threads = True
    url = f'http://127.0.0.1:{server.server_port}'
    if sys.stdout:
        print(f'运输比价智能体已启动：{url}', flush=True)
    if not args.no_browser:
        threading.Timer(.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    run()
