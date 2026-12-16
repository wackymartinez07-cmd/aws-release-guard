import argparse
import http.server
import json
from pathlib import Path

from sandbox import WORK
from src.process import stop_with_parent

FIXTURE = json.loads((Path(__file__).resolve().parent.parent / 'fixtures/workload.json').read_text())
FAULT = WORK / 'green-fault.json'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('color', choices=('blue', 'green'))
    parser.add_argument('--parent', type=int, required=True)
    args = parser.parse_args()
    stop_with_parent(args.parent)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/ready':
                status, body = 200, b'ready\n'
            elif self.path == '/health':
                fail = False
                if args.color == 'green' and FAULT.exists():
                    state = json.loads(FAULT.read_text())
                    state['remaining'] -= 1
                    if state['remaining'] == 0:
                        FAULT.unlink()
                        fail = True
                    else:
                        temporary = FAULT.with_suffix('.tmp')
                        temporary.write_text(json.dumps(state))
                        temporary.replace(FAULT)
                status = 503 if fail else 200
                body = json.dumps({'color': args.color, 'response': FIXTURE['responses'][args.color]},
                                  sort_keys=True).encode()
            else:
                status, body = 404, b'not found\n'
            self.send_response(status)
            self.send_header('Content-Type', 'application/json' if self.path == '/health' else 'text/plain')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    port = {'blue': 8101, 'green': 8102}[args.color]
    http.server.HTTPServer(('127.0.0.1', port), Handler).serve_forever()


if __name__ == '__main__':
    main()
