import argparse
import http.server

from sandbox import request
from src.process import stop_with_parent
from src.route import Route


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--parent', type=int, required=True)
    args = parser.parse_args()
    stop_with_parent(args.parent)
    route = Route()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/ready':
                status, body = 200, b'ready\n'
            elif self.path == '/health':
                try:
                    color = route.target()
                    if color is None:
                        raise ValueError('route not set')
                    port = {'blue': 8101, 'green': 8102}[color]
                    status, body, _ = request('GET', f'http://127.0.0.1:{port}/health')
                except (AssertionError, ValueError, OSError):
                    status, body = 503, b'route unavailable\n'
            else:
                status, body = 404, b'not found\n'
            self.send_response(status)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    http.server.HTTPServer(('127.0.0.1', 8103), Handler).serve_forever()


if __name__ == '__main__':
    main()
