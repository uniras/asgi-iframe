# asgi-iframe

Show a FastAPI / Starlette (any ASGI) app in an iframe inside a [marimo](https://marimo.io) notebook — **without opening a socket or starting a server**.

Handy where you can't run `uvicorn` and open a port, such as [molab](https://molab.marimo.io) or other hosted notebooks.

```python
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from asgi_iframe import asgi_iframe

app = FastAPI()

@app.get("/api/hello")
def hello(name: str = "World"):
    return {"message": f"Hello, {name}!"}

@app.get("/", response_class=HTMLResponse)
def index():
    return """<!doctype html><html><body>
      <button onclick="fetch('/api/hello?name=marimo').then(r => r.json())
                         .then(j => this.textContent = j.message)">Say hello</button>
    </body></html>"""

asgi_iframe(app, "/")  # last expression of a cell -> rendered as output
```

## Installation

```bash
pip install asgi-iframe
```

The runtime dependencies are `anywidget` and `traitlets`. marimo itself is expected to be installed already (or use `pip install "asgi-iframe[marimo]"`).

## Usage

```python
asgi_iframe(app, "/")                          # GET an endpoint and show the HTML it returns
asgi_iframe(app, "<!doctype html>...")         # show an HTML string; its requests still go to `app`
asgi_iframe(app, "/", height=600, toolbar=False, lifespan=True)
```

| Argument   | Default | Description |
|------------|---------|-------------|
| `app`      |         | Any ASGI application (FastAPI, Starlette, ...). |
| `page`     | `"/"`   | A path is fetched with GET; a string starting with `<` is used as the HTML itself. |
| `height`   | `500`   | Height of the iframe in pixels. |
| `toolbar`  | `True`  | Show a small bar with back / reload buttons and the current path. |
| `lifespan` | `True`  | Run the app's lifespan startup before the first request (`request.state` works). |

`asgi_iframe()` returns `mo.ui.anywidget(AsgiFrame(...))`. The underlying `AsgiFrame` widget is also exported.

### What is routed to the app

Everything that targets the page's own origin:

- `fetch()` and `XMLHttpRequest` (so htmx works)
- link clicks and form submissions (GET / POST, urlencoded or multipart) — the page is replaced in the iframe
- subresources: `<script src>`, `<link rel=stylesheet|icon|preload|modulepreload>`, `<img>`, `<source>`, `<video>`, `<audio>`, `<track>`, plus `url()` / `@import` in stylesheets and `<style>` blocks
- elements inserted later (e.g. by htmx swaps): `<img>`, `<link>`, `<source>`, ...

Redirects are followed and cookies set by the app are kept for the lifetime of the widget. Absolute URLs to other hosts are left to the browser.

### Static files

Serve them from the app, exactly as you would in production:

```python
import marimo as mo
from fastapi.staticfiles import StaticFiles

app.mount("/static", StaticFiles(directory=mo.notebook_dir() / "static"), name="static")
```

```html
<link rel="stylesheet" href="/static/style.css">
<script src="/static/app.js"></script>
```

## How it works

An ASGI app is just an async callable, `await app(scope, receive, send)`. `uvicorn` only translates socket bytes into those calls, so this package replaces the socket with anywidget's message channel:

1. The page is rendered into an `<iframe srcdoc>` together with a small shim script.
2. The shim overrides `fetch` / `XMLHttpRequest` and intercepts navigation; requests for the virtual origin `http://asgi.local` are posted to the widget.
3. The widget sends them to Python, which builds an ASGI `scope` and calls the app directly on the running event loop.
4. The response is sent back and turned into a `Response` / XHR result, or into a new page. Subresources become `blob:` URLs.

## Limitations

- Responses are buffered: streaming responses arrive all at once, and SSE / WebSocket are not supported.
- Relative `import` statements inside JavaScript modules don't resolve (scripts are loaded from `blob:` URLs). Bundle your modules or use absolute CDN URLs.
- `srcset` and `<script src>` elements inserted after the page has loaded are not rewritten.
- The lifespan shutdown event is never sent; re-running the cell creates a new widget.
- `document.cookie` in the page does not see the app's cookies.
- Developed and tested with marimo (local server). Running in marimo's WebAssembly mode and in Jupyter has not been tested.

## License

MIT
