"""Serve one project WSGI app on a pre-bound IPv4 loopback socket."""

import re

from .tools import ToolError

# This entry point runs inside the normal shell sandbox. The parent passes a
# listening socket, never the ability to bind a different interface or port.
_SERVER = """
import importlib, socket, sys
from wsgiref.simple_server import WSGIServer, WSGIRequestHandler
listener = socket.socket(fileno=int(sys.argv[1]))
app = getattr(importlib.import_module(sys.argv[2]), sys.argv[3])
with WSGIServer(listener.getsockname(), WSGIRequestHandler, bind_and_activate=False) as server:
    server.socket.close()
    server.socket = listener
    server.server_name, server.server_port = listener.getsockname()
    server.setup_environ()
    server.set_app(app)
    print("WSGI ready", flush=True)
    server.serve_forever()
"""


def validate(app, port):
    if not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*", app, re.ASCII):
        raise ToolError("invalid_args", "Use module:callable, e.g. main:application")
    if type(port) is not int or (port and not 1024 <= port <= 65535):
        raise ToolError("invalid_args", "Use 0 or a port between 1024 and 65535")


def bind(listener, port):
    try:
        listener.bind(("127.0.0.1", port))
        listener.listen()
    except OSError as exc:
        raise ToolError("denied", "Cannot reserve that loopback port") from exc
    return "http://127.0.0.1:%d/" % listener.getsockname()[1]


def program(app, fd):
    return ["python3", "-c", _SERVER, str(fd), *app.split(":")]
