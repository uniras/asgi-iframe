"""Display an ASGI app (FastAPI / Starlette) inside an iframe in a marimo notebook.

No sockets and no server: fetch / XMLHttpRequest calls, link navigation and form
submissions inside the iframe are forwarded to Python over anywidget messages, and
the app is invoked directly with ``await app(scope, receive, send)``.

    from asgi_iframe import asgi_iframe
    asgi_iframe(app, "/")                   # path of an endpoint that returns HTML
    asgi_iframe(app, "<!doctype html>...")  # a complete HTML page as a string

Subresources such as <script src>, <link rel=stylesheet> and <img> are also loaded
through the app and swapped for blob: URLs, so FastAPI ``StaticFiles`` mounts work as-is.
"""

from ._frame import VIRTUAL_ORIGIN, AsgiFrame, asgi_iframe

__all__ = ["AsgiFrame", "VIRTUAL_ORIGIN", "asgi_iframe"]
__version__ = "0.1.0"
