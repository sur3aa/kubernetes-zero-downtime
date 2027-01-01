"""A small web app that behaves like a real one: slow to start, busy while it works, polite when it stops.

GET /       does a little work and says which version answered
GET /ready  says whether this copy should get customers yet
GET /live   says whether this copy is still able to work
GET /hang   makes this copy get stuck for ever, like a deadlock
"""
import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = os.environ.get("VERSION", "1")
WARM_UP = float(os.environ.get("WARM_UP_SECONDS", "5"))
FAULT = os.environ.get("FAULT", "")  # "errors": this version can't serve anyone
started = time.monotonic()
stuck = threading.Event()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if stuck.is_set():
            threading.Event().wait()
        warm = time.monotonic() - started > WARM_UP
        works = warm and FAULT != "errors"
        if self.path == "/live":
            return self.say(200, "alive")
        if self.path == "/hang":
            self.say(200, "stuck from now on")
            return stuck.set()
        if self.path == "/":
            time.sleep(0.2)
        self.say(200 if works else 503, VERSION if works else "not able to serve")

    def say(self, status, text):
        body = text.encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class Server(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = False  # so that stopping waits for the requests already being answered


if __name__ == "__main__":
    server = Server(("", 8080), Handler)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown).start())
    server.serve_forever()
    server.server_close()
