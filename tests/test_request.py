"""Python-side tests: call the app through AsgiFrame.request without a browser."""

import asyncio
import base64
import json
from contextlib import asynccontextmanager

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse

from asgi_iframe import VIRTUAL_ORIGIN, AsgiFrame


def make_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app):
        yield {"greeting": "from-lifespan"}

    app = FastAPI(lifespan=lifespan)

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        return f"<h1>{request.state.greeting}</h1>"

    @app.get("/api/add")
    def add(x: int, y: int):
        return {"sum": x + y}

    @app.post("/login")
    def login(user: str = Form()):
        response = RedirectResponse("/me", status_code=303)
        response.set_cookie("user", user)
        return response

    @app.get("/me")
    def me(request: Request):
        return {"user": request.cookies.get("user")}

    @app.get("/stream")
    def stream():
        return StreamingResponse(iter([b"a", b"b", b"c"]), media_type="text/plain")

    return app


def run(coro):
    return asyncio.run(coro)


def body(res: dict) -> bytes:
    return base64.b64decode(res["body"])


def test_html_page_with_lifespan_state():
    frame = AsgiFrame(make_app())
    res = run(frame.request("GET", f"{VIRTUAL_ORIGIN}/", []))
    assert res["status"] == 200
    assert body(res) == b"<h1>from-lifespan</h1>"


def test_json_endpoint_with_query():
    frame = AsgiFrame(make_app(), lifespan=False)
    res = run(frame.request("GET", f"{VIRTUAL_ORIGIN}/api/add?x=2&y=3", []))
    assert res["status"] == 200
    assert json.loads(body(res)) == {"sum": 5}


def test_form_post_redirect_and_cookie():
    frame = AsgiFrame(make_app(), lifespan=False)
    res = run(frame.request(
        "POST", f"{VIRTUAL_ORIGIN}/login",
        [("content-type", "application/x-www-form-urlencoded")], b"user=alice",
    ))
    assert res["redirected"] is True
    assert res["url"] == f"{VIRTUAL_ORIGIN}/me"
    assert json.loads(body(res)) == {"user": "alice"}
    # the cookie is kept for later requests
    res = run(frame.request("GET", f"{VIRTUAL_ORIGIN}/me", []))
    assert json.loads(body(res)) == {"user": "alice"}


def test_streaming_response_is_buffered():
    frame = AsgiFrame(make_app(), lifespan=False)
    res = run(frame.request("GET", f"{VIRTUAL_ORIGIN}/stream", []))
    assert body(res) == b"abc"


def test_not_found():
    frame = AsgiFrame(make_app(), lifespan=False)
    res = run(frame.request("GET", f"{VIRTUAL_ORIGIN}/nope", []))
    assert res["status"] == 404
    assert res["statusText"] == "Not Found"


def test_html_string_page():
    frame = AsgiFrame(make_app(), "<!doctype html><p>hi</p>")
    assert frame.html.startswith("<!doctype html>")
    assert frame.path == "/"
