import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    from asgi_iframe import asgi_iframe
    return (asgi_iframe,)


@app.cell
def _():
    from datetime import datetime

    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse
    from pydantic import BaseModel

    api = FastAPI(title="Hello World")

    class Greeting(BaseModel):
        name: str
        message: str = "Hello"

    @api.get("/api/hello")
    def hello(name: str = "World"):
        return {"message": f"Hello, {name}!", "time": datetime.now().isoformat(timespec="seconds")}

    @api.post("/api/greet")
    def greet(g: Greeting):
        return {"message": f"{g.message}, {g.name}!"}

    INDEX = """<!doctype html>
    <html lang="en">
    <head>
      <meta charset="utf-8">
      <title>Hello World</title>
      <style>
        body { font-family: system-ui, sans-serif; max-width: 560px; margin: 2rem auto; padding: 0 1rem; }
        input, button { font: inherit; padding: .3rem .6rem; }
        pre { background: #f4f4f4; padding: .6rem; border-radius: 6px; min-height: 1.5em; }
      </style>
    </head>
    <body>
      <h1>Hello World</h1>
      <p><input id="name" value="marimo"></p>
      <p>
        <button id="get">GET /api/hello</button>
        <button id="post">POST /api/greet</button>
      </p>
      <pre id="out"></pre>
      <script>
        const out = document.getElementById("out");
        const name = () => document.getElementById("name").value;
        const show = async (res) => { out.textContent = JSON.stringify(await res.json(), null, 2); };

        document.getElementById("get").onclick = async () =>
          show(await fetch("/api/hello?name=" + encodeURIComponent(name())));

        document.getElementById("post").onclick = async () =>
          show(await fetch("/api/greet", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name: name(), message: "Hi" }),
          }));
      </script>
    </body>
    </html>"""

    @api.get("/", response_class=HTMLResponse)
    def index():
        return INDEX
    return (api,)


@app.cell
def _(api, asgi_iframe):
    asgi_iframe(api, "/", height=360)
    return


if __name__ == "__main__":
    app.run()
