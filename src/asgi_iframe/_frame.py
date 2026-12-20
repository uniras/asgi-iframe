"""Implementation of the :class:`AsgiFrame` widget and :func:`asgi_iframe`."""

from __future__ import annotations

import asyncio
import base64
import threading
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

import anywidget
import traitlets

VIRTUAL_ORIGIN = "http://asgi.local"
_REDIRECTS = {301, 302, 303, 307, 308}

# ---------------------------------------------------------------------------
# Shim injected into the iframe: relays fetch / XHR / <a> / <form> to the parent widget
# ---------------------------------------------------------------------------
_SHIM = r"""
(() => {
  const ORIGIN = "__ORIGIN__";
  const CURRENT = new URL(__PATH__, ORIGIN);
  const realFetch = window.fetch.bind(window);
  const pending = new Map();
  let seq = 0;

  addEventListener("message", (ev) => {
    const d = ev.data;
    if (ev.source !== parent || !d || !d.__asgi || d.kind !== "response") return;
    const p = pending.get(d.id);
    if (p) { pending.delete(d.id); p(d.res); }
  });
  const call = (kind, req) => new Promise((resolve) => {
    const id = ++seq;
    pending.set(id, resolve);
    parent.postMessage({ __asgi: true, kind, id, req }, "*");
  });

  // A srcdoc iframe resolves relative URLs (e.g. in `new Request("/api")`) against the parent (marimo)
  // origin; map those to the virtual origin. Compare with self.origin, the document's real origin:
  // location.origin is derived from "about:srcdoc" and is always "null", which would wrongly match
  // the "null" origin of data: URLs.
  const sameAsHost = (url) => /^https?:$/.test(url.protocol) && url.origin === self.origin;
  const resolveUrl = (u) => {
    const url = new URL(u, CURRENT);
    return sameAsHost(url) ? new URL(url.pathname + url.search + url.hash, ORIGIN) : url;
  };
  const isInternal = (url) => url.origin === ORIGIN;

  const toB64 = (buf) => {
    const bytes = new Uint8Array(buf);
    let s = "";
    for (let i = 0; i < bytes.length; i += 0x8000)
      s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return btoa(s);
  };
  const fromB64 = (b64) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));

  // Normalize through a Request object (lets the browser handle FormData multipart boundaries etc.)
  async function encode(request, url = request.url) {
    const body = ["GET", "HEAD"].includes(request.method) ? null : toB64(await request.arrayBuffer());
    return { method: request.method, url, headers: [...request.headers], body };
  }

  // ---- fetch -------------------------------------------------------------
  window.fetch = async (input, init) => {
    const raw = input instanceof Request ? input.url : String(input);
    const url = resolveUrl(raw);
    if (!isInternal(url)) return realFetch(input, init);
    const base = input instanceof Request ? new Request(input, init) : new Request(url.href, init);
    const res = await call("fetch", await encode(base, url.href));   // only the URL is replaced with the virtual one
    if (res.error) throw new TypeError("ASGI: " + res.error);
    const nullBody = [101, 204, 205, 304].includes(res.status);
    const response = new Response(nullBody ? null : fromB64(res.body), {
      status: res.status, statusText: res.statusText, headers: res.headers,
    });
    Object.defineProperty(response, "url", { value: res.url });
    Object.defineProperty(response, "redirected", { value: res.redirected });
    return response;
  };

  // ---- XMLHttpRequest (for htmx and friends) ------------------------------
  const RealXHR = window.XMLHttpRequest;
  class AsgiXHR extends EventTarget {
    constructor() {
      super();
      this.readyState = 0; this.status = 0; this.statusText = "";
      this.response = null; this.responseText = ""; this.responseURL = "";
      this.responseType = ""; this.timeout = 0; this.withCredentials = false;
      this.upload = new EventTarget();
      this._headers = []; this._resHeaders = []; this._aborted = false; this._real = null;
    }
    _fire(type) {
      const ev = new ProgressEvent(type);
      const h = this["on" + type];
      if (typeof h === "function") h.call(this, ev);
      this.dispatchEvent(ev);
    }
    _state(n) { this.readyState = n; this._fire("readystatechange"); }
    open(method, url, async = true, user, password) {
      const u = resolveUrl(url);
      if (!isInternal(u)) {           // external URLs go through the real XHR
        const real = new RealXHR();
        this._real = real;
        for (const k of ["readystatechange", "load", "error", "abort", "timeout", "loadend", "progress", "loadstart"]) {
          real.addEventListener(k, () => {
            for (const p of ["readyState", "status", "statusText", "responseURL"]) this[p] = real[p];
            try { this.response = real.response; } catch {}
            try { this.responseText = real.responseText; } catch {}
            this._fire(k);
          });
        }
        real.open(method, url, async, user, password);
        return;
      }
      this._method = method.toUpperCase(); this._url = u.href;
      this._state(1);
    }
    setRequestHeader(k, v) { this._real ? this._real.setRequestHeader(k, v) : this._headers.push([k, v]); }
    overrideMimeType(m) { this._real && this._real.overrideMimeType(m); }
    getResponseHeader(name) {
      if (this._real) return this._real.getResponseHeader(name);
      const hit = this._resHeaders.filter(([k]) => k.toLowerCase() === name.toLowerCase());
      return hit.length ? hit.map(([, v]) => v).join(", ") : null;
    }
    getAllResponseHeaders() {
      if (this._real) return this._real.getAllResponseHeaders();
      return this._resHeaders.map(([k, v]) => `${k}: ${v}`).join("\r\n");
    }
    abort() {
      if (this._real) return this._real.abort();
      this._aborted = true; this._fire("abort"); this._fire("loadend");
    }
    async send(body = null) {
      if (this._real) { this._real.responseType = this.responseType; this._real.timeout = this.timeout; return this._real.send(body); }
      this._fire("loadstart");
      let res;
      try {
        const init = { method: this._method, headers: this._headers };
        if (body != null && !["GET", "HEAD"].includes(this._method)) init.body = body;
        res = await call("fetch", await encode(new Request(this._url, init)));
      } catch (e) { res = { error: String(e) }; }
      if (this._aborted) return;
      if (res.error) { this._state(4); this._fire("error"); this._fire("loadend"); return; }
      this.status = res.status; this.statusText = res.statusText;
      this.responseURL = res.url; this._resHeaders = res.headers;
      this._state(2); this._state(3);
      const bytes = fromB64(res.body);
      const text = new TextDecoder().decode(bytes);
      this.responseText = text;
      switch (this.responseType) {
        case "json": try { this.response = JSON.parse(text); } catch { this.response = null; } break;
        case "arraybuffer": this.response = bytes.buffer; break;
        case "blob": this.response = new Blob([bytes], { type: this.getResponseHeader("content-type") || "" }); break;
        case "document": this.response = new DOMParser().parseFromString(text, "text/html"); break;
        default: this.response = text;
      }
      this._state(4); this._fire("load"); this._fire("loadend");
    }
  }
  AsgiXHR.UNSENT = 0; AsgiXHR.OPENED = 1; AsgiXHR.HEADERS_RECEIVED = 2; AsgiXHR.LOADING = 3; AsgiXHR.DONE = 4;
  window.XMLHttpRequest = AsgiXHR;

  // ---- Page navigation (links and forms) ----------------------------------
  const navigate = async (request) => call("navigate", await encode(request));

  document.addEventListener("click", (ev) => {
    if (ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    const a = ev.target.closest && ev.target.closest("a[href]");
    if (!a || (a.target && a.target !== "_self") || a.hasAttribute("download")) return;
    const href = a.getAttribute("href");
    if (href.startsWith("#") || href.startsWith("javascript:")) return;
    const url = resolveUrl(href);
    if (!isInternal(url)) { ev.preventDefault(); window.open(url.href, "_blank", "noopener"); return; }
    ev.preventDefault();
    navigate(new Request(url.href));
  });

  document.addEventListener("submit", (ev) => {
    if (ev.defaultPrevented) return;
    const form = ev.target;
    const submitter = ev.submitter;
    const action = resolveUrl(submitter?.getAttribute("formaction") || form.getAttribute("action") || CURRENT.href);
    if (!isInternal(action)) return;
    ev.preventDefault();
    const method = (submitter?.getAttribute("formmethod") || form.getAttribute("method") || "GET").toUpperCase();
    const data = new FormData(form, submitter);
    if (method === "GET") {
      action.search = new URLSearchParams(data).toString();
      navigate(new Request(action.href));
    } else {
      const enctype = submitter?.getAttribute("formenctype") || form.getAttribute("enctype") || "application/x-www-form-urlencoded";
      const body = enctype === "multipart/form-data" ? data : new URLSearchParams(data);
      navigate(new Request(action.href, { method, body }));
    }
  });

  // ---- Load dynamically inserted img / link / source etc. through the app ----
  const ATTR = { IMG: "src", SOURCE: "src", VIDEO: "src", AUDIO: "src", TRACK: "src", INPUT: "src", LINK: "href" };
  const fix = async (el) => {
    const attr = ATTR[el.tagName];
    if (!attr || (el.tagName === "INPUT" && el.type !== "image")) return;
    if (el.tagName === "LINK" && !/stylesheet|icon|preload/i.test(el.rel)) return;
    const raw = el.getAttribute(attr);
    if (!raw || /^(blob:|data:|#)/i.test(raw)) return;
    const url = resolveUrl(raw);
    if (!isInternal(url)) return;
    const res = await call("resource", { url: url.href });
    if (res.url && el.getAttribute(attr) === raw) el.setAttribute(attr, res.url);
  };
  new MutationObserver((muts) => {
    for (const m of muts) {
      if (m.type === "attributes") { fix(m.target); continue; }
      for (const n of m.addedNodes) {
        if (n.nodeType !== 1) continue;
        fix(n);
        n.querySelectorAll?.("img,source,video,audio,track,input,link").forEach(fix);
      }
    }
  }).observe(document.documentElement, { subtree: true, childList: true, attributes: true, attributeFilter: ["src", "href"] });
})();
"""

# ---------------------------------------------------------------------------
# Widget-side JS: creates the iframe and bridges shim postMessages with Python messages
# ---------------------------------------------------------------------------
_ESM = r"""
const SHIM = __SHIM__;
const ORIGIN = "__ORIGIN__";
const NULL_BODY = [101, 204, 205, 304];
const fromB64 = (b64) => Uint8Array.from(atob(b64 || ""), (c) => c.charCodeAt(0));
const header = (res, name) => (res.headers.find(([k]) => k.toLowerCase() === name) || [, ""])[1];
const esc = (s) => String(s).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));

// Return the virtual URL if the reference targets the ASGI app (not external / special schemes)
function internalUrl(raw, base) {
  if (!raw || /^(data:|blob:|javascript:|about:|#)/i.test(raw.trim())) return null;
  let url;
  try { url = new URL(raw, base); } catch { return null; }
  if (/^https?:$/.test(url.protocol) && url.origin === self.origin)
    url = new URL(url.pathname + url.search + url.hash, ORIGIN);
  return url.origin === ORIGIN ? url : null;
}

function render({ model, el }) {
  const wrap = document.createElement("div");
  wrap.style.cssText = "display:flex;flex-direction:column;border:1px solid #8884;border-radius:6px;overflow:hidden";
  const bar = document.createElement("div");
  bar.style.cssText = "display:flex;gap:6px;align-items:center;padding:3px 6px;font:12px ui-monospace,monospace;background:#8881";
  const back = document.createElement("button"); back.textContent = "←";
  const reload = document.createElement("button"); reload.textContent = "⟳";
  for (const b of [back, reload]) b.style.cssText = "border:none;background:none;cursor:pointer;font-size:13px;padding:0 4px";
  const addr = document.createElement("span"); addr.style.cssText = "opacity:.7;overflow:hidden;white-space:nowrap;text-overflow:ellipsis";
  bar.append(back, reload, addr);
  const iframe = document.createElement("iframe");
  iframe.style.cssText = "width:100%;border:none;background:white";
  iframe.style.height = model.get("height") + "px";
  wrap.append(bar, iframe);
  if (!model.get("toolbar")) bar.style.display = "none";
  el.appendChild(wrap);

  // ---- Round trips to Python ---------------------------------------------
  const pending = new Map();
  let seq = 0;
  const request = (req) => new Promise((resolve) => {
    const id = ++seq;
    pending.set(id, resolve);
    model.send({ type: "request", id, req });
  });
  model.on("msg:custom", (msg) => {
    if (msg.type !== "response") return;
    const p = pending.get(msg.id);
    if (p) { pending.delete(msg.id); p(msg.res); }
  });
  const get = (url) => request({ method: "GET", url, headers: [], body: null });

  // ---- Turn subresources (script / link / img / CSS url()) into blob: URLs ----
  let blobs = new Map();          // virtual URL -> Promise<blob URL> (per page)
  async function rewriteCss(css, base) {
    const refs = new Set();
    css.replace(/url\(\s*(['"]?)([^'")]+)\1\s*\)|@import\s+(['"])([^'"]+)\3/g, (_, _q, a, _q2, b) => { refs.add(a || b); return _; });
    const map = new Map();
    await Promise.all([...refs].map(async (ref) => {
      const u = internalUrl(ref, base);
      if (u) { const b = await resource(u.href); if (b) map.set(ref, b); }
    }));
    return css
      .replace(/url\(\s*(['"]?)([^'")]+)\1\s*\)/g, (m, q, ref) => map.has(ref) ? `url("${map.get(ref)}")` : m)
      .replace(/@import\s+(['"])([^'"]+)\1/g, (m, q, ref) => map.has(ref) ? `@import "${map.get(ref)}"` : m);
  }
  function resource(url) {
    if (!blobs.has(url)) {
      blobs.set(url, (async () => {
        const res = await get(url);
        if (res.error || res.status >= 400) { console.warn("[asgi_iframe] resource failed:", url, res.status ?? res.error); return null; }
        const type = header(res, "content-type");
        let data = fromB64(res.body);
        if (type.includes("text/css")) data = await rewriteCss(new TextDecoder().decode(data), res.url);
        return URL.createObjectURL(new Blob([data], { type }));
      })());
    }
    return blobs.get(url);
  }
  const SUBRESOURCES = [
    ["script[src]", "src"], ["img[src]", "src"], ["source[src]", "src"], ["video[src]", "src"],
    ["video[poster]", "poster"], ["audio[src]", "src"], ["track[src]", "src"], ["input[type=image][src]", "src"],
    ["link[href]:is([rel~=stylesheet i],[rel~=icon i],[rel~=preload i],[rel~=modulepreload i])", "href"],
  ];
  async function prepare(html, path) {
    const page = new URL(path, ORIGIN).href;
    const doc = new DOMParser().parseFromString(html, "text/html");
    const jobs = [];
    for (const [sel, attr] of SUBRESOURCES) {
      for (const node of doc.querySelectorAll(sel)) {
        const u = internalUrl(node.getAttribute(attr), page);
        if (u) jobs.push(resource(u.href).then((b) => b && node.setAttribute(attr, b)));
      }
    }
    for (const style of doc.querySelectorAll("style")) {
      jobs.push(rewriteCss(style.textContent, page).then((css) => { style.textContent = css; }));
    }
    await Promise.all(jobs);
    const shim = doc.createElement("script");
    shim.textContent = SHIM.replace("__PATH__", () => JSON.stringify(path));
    doc.head.prepend(shim);
    const doctype = doc.doctype ? new XMLSerializer().serializeToString(doc.doctype) : "<!doctype html>";
    return doctype + "\n" + doc.documentElement.outerHTML;
  }

  // ---- Rendering and navigation -------------------------------------------
  const history = [];
  let current = null;   // { html, path } (keeps the HTML before rewriting)
  let token = 0;
  async function show(html, path, push = true) {
    const my = ++token;
    if (push && current) history.push(current);
    current = { html, path };
    addr.textContent = path;
    back.disabled = history.length === 0;
    const old = blobs;
    blobs = new Map();
    const doc = await prepare(html, path);
    if (my !== token) return;
    iframe.srcdoc = doc;
    setTimeout(() => old.forEach((p) => p.then((u) => u && URL.revokeObjectURL(u))), 5000);
  }
  const errorPage = (title, detail) => `<!doctype html><html><head><meta charset="utf-8"></head>
    <body style="font-family:sans-serif;padding:1em"><h3>${esc(title)}</h3><pre style="white-space:pre-wrap">${esc(detail)}</pre></body></html>`;
  const pathOf = (url) => { const u = new URL(url); return u.pathname + u.search + u.hash; };

  async function navigate(req, push = true) {
    const res = await request(req);
    if (res.error) return show(errorPage("ASGI error", res.error), pathOf(req.url), push);
    const text = new TextDecoder().decode(fromB64(res.body));
    const ctype = header(res, "content-type");
    let html;
    if (ctype.includes("html")) html = text;
    else if (res.status >= 400) html = errorPage(`${res.status} ${res.statusText}`, text);
    else html = `<!doctype html><html><head><meta charset="utf-8"></head><body><pre style="white-space:pre-wrap">${esc(text)}</pre></body></html>`;
    return show(html, pathOf(res.url), push);
  }

  const onMessage = async (ev) => {
    if (ev.source !== iframe.contentWindow) return;
    const d = ev.data;
    if (!d || !d.__asgi) return;
    let res = {};
    if (d.kind === "fetch") res = await request(d.req);
    else if (d.kind === "navigate") await navigate(d.req);
    else if (d.kind === "resource") res = { url: await resource(d.req.url) };
    iframe.contentWindow?.postMessage({ __asgi: true, kind: "response", id: d.id, res }, "*");
  };
  window.addEventListener("message", onMessage);

  back.onclick = () => { const prev = history.pop(); if (prev) show(prev.html, prev.path, false); };
  reload.onclick = () => {
    if (!current) return;
    if (model.get("html") && history.length === 0) show(model.get("html"), current.path, false);
    else navigate({ method: "GET", url: new URL(current.path, ORIGIN).href, headers: [], body: null }, false);
  };

  const start = () => {
    history.length = 0; current = null;
    const html = model.get("html"), path = model.get("path");
    if (html) show(html, path, false);
    else navigate({ method: "GET", url: new URL(path, ORIGIN).href, headers: [], body: null }, false);
  };
  model.on("change:html", start);
  model.on("change:path", start);
  model.on("change:height", () => { iframe.style.height = model.get("height") + "px"; });
  start();

  return () => {
    window.removeEventListener("message", onMessage);
    blobs.forEach((p) => p.then((u) => u && URL.revokeObjectURL(u)));
  };
}
export default { render };
"""


def _build_esm() -> str:
    import json

    shim = _SHIM.replace("__ORIGIN__", VIRTUAL_ORIGIN)
    return _ESM.replace("__SHIM__", json.dumps(shim)).replace('"__ORIGIN__"', json.dumps(VIRTUAL_ORIGIN))


class AsgiFrame(anywidget.AnyWidget):
    """anywidget that renders an ASGI app in an iframe without sockets."""

    _esm = _build_esm()
    html = traitlets.Unicode("").tag(sync=True)
    path = traitlets.Unicode("/").tag(sync=True)
    height = traitlets.Int(500).tag(sync=True)
    toolbar = traitlets.Bool(True).tag(sync=True)

    def __init__(self, app: Any, page: str = "/", *, height: int = 500,
                 toolbar: bool = True, lifespan: bool = True, **kwargs: Any) -> None:
        is_html = page.lstrip().startswith("<")
        super().__init__(html=page if is_html else "", path="/" if is_html else page,
                         height=height, toolbar=toolbar, **kwargs)
        self._app = app
        self._use_lifespan = lifespan
        self._lifespan_ready: asyncio.Future | None = None
        self._lifespan_state: dict[str, Any] = {}
        self._cookies: dict[str, str] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self.on_msg(self._on_msg)

    # ---- Incoming messages -> schedule async handling ----------------------
    def _on_msg(self, _widget: Any, content: dict, _buffers: list) -> None:
        if not isinstance(content, dict) or content.get("type") != "request":
            return
        coro = self._respond(content["id"], content["req"])
        try:
            asyncio.get_running_loop().create_task(coro)   # marimo kernel / Pyodide loop
        except RuntimeError:
            asyncio.run_coroutine_threadsafe(coro, self._background_loop())

    def _background_loop(self) -> asyncio.AbstractEventLoop:
        # Dedicated loop for when no loop is running (keeps app state bound to one loop)
        if self._loop is None:
            self._loop = asyncio.new_event_loop()
            threading.Thread(target=self._loop.run_forever, daemon=True).start()
        return self._loop

    async def _respond(self, msg_id: int, req: dict) -> None:
        try:
            res = await self.request(req["method"], req["url"], req.get("headers") or [],
                                     base64.b64decode(req["body"]) if req.get("body") else b"")
        except Exception as e:  # noqa: BLE001  show app exceptions in the page
            import traceback
            res = {"error": "".join(traceback.format_exception(e))}
        self.send({"type": "response", "id": msg_id, "res": res})

    # ---- lifespan ----------------------------------------------------------
    async def _ensure_lifespan(self) -> None:
        if not self._use_lifespan:
            return
        if self._lifespan_ready is None:
            loop = asyncio.get_running_loop()
            self._lifespan_ready = loop.create_future()
            queue: asyncio.Queue = asyncio.Queue()
            queue.put_nowait({"type": "lifespan.startup"})
            ready = self._lifespan_ready

            async def receive() -> dict:
                return await queue.get()   # never send shutdown (lives as long as the widget)

            async def send(message: dict) -> None:
                if message["type"] == "lifespan.startup.failed" and not ready.done():
                    ready.set_exception(RuntimeError(message.get("message", "startup failed")))
                elif message["type"] == "lifespan.startup.complete" and not ready.done():
                    ready.set_result(None)

            scope = {"type": "lifespan", "asgi": {"version": "3.0", "spec_version": "2.0"},
                     "state": self._lifespan_state}

            async def run() -> None:
                try:
                    await self._app(scope, receive, send)
                except Exception:  # noqa: BLE001  app without lifespan support
                    pass
                if not ready.done():
                    ready.set_result(None)

            self._lifespan_task = loop.create_task(run())
        await self._lifespan_ready

    # ---- A single request (follows redirects, keeps cookies) ---------------
    async def request(self, method: str, url: str, headers: list, body: bytes = b"") -> dict:
        await self._ensure_lifespan()
        redirected = False
        for _ in range(20):
            status, res_headers, res_body = await self._call(method, url, headers, body)
            location = next((v for k, v in res_headers if k.lower() == "location"), None)
            if status in _REDIRECTS and location:
                url = urljoin(url, location)
                redirected = True
                if status == 303 or (status in (301, 302) and method != "HEAD"):
                    method, body = ("GET" if method != "HEAD" else "HEAD"), b""
                    headers = [(k, v) for k, v in headers if k.lower() not in ("content-type", "content-length")]
                if urlsplit(url).netloc != urlsplit(VIRTUAL_ORIGIN).netloc:
                    break   # stop at redirects to external hosts
                continue
            break
        from http import HTTPStatus
        try:
            reason = HTTPStatus(status).phrase
        except ValueError:
            reason = ""
        return {"status": status, "statusText": reason, "headers": res_headers,
                "body": base64.b64encode(res_body).decode(), "url": url, "redirected": redirected}

    async def _call(self, method: str, url: str, headers: list, body: bytes):
        parts = urlsplit(url)
        raw_path = parts.path or "/"
        hdrs = [(k.lower().encode("latin-1"), str(v).encode("latin-1")) for k, v in headers
                if k.lower() not in ("host", "cookie", "content-length")]
        hdrs.append((b"host", parts.netloc.encode()))
        if body:
            hdrs.append((b"content-length", str(len(body)).encode()))
        if self._cookies:
            hdrs.append((b"cookie", "; ".join(f"{k}={v}" for k, v in self._cookies.items()).encode()))
        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"}, "http_version": "1.1",
            "method": method, "scheme": parts.scheme, "path": unquote(raw_path),
            "raw_path": raw_path.encode(), "query_string": parts.query.encode(), "root_path": "",
            "headers": hdrs, "server": (parts.hostname, parts.port or 80), "client": ("marimo", 0),
            "state": dict(self._lifespan_state),
        }
        sent = False
        done = asyncio.Event()
        status = 500
        res_headers: list[tuple[str, str]] = []
        chunks: list[bytes] = []

        async def receive() -> dict:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await done.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                for k, v in message.get("headers", []):
                    res_headers.append((k.decode("latin-1"), v.decode("latin-1")))
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    done.set()

        try:
            await self._app(scope, receive, send)
        finally:
            done.set()
        for k, v in res_headers:
            if k.lower() == "set-cookie":
                for name, morsel in SimpleCookie(v).items():
                    if morsel["max-age"] == "0" or (morsel["expires"] and "1970" in morsel["expires"]):
                        self._cookies.pop(name, None)
                    else:
                        self._cookies[name] = morsel.value
        return status, res_headers, b"".join(chunks)


def asgi_iframe(app: Any, page: str = "/", *, height: int = 500,
                toolbar: bool = True, lifespan: bool = True):
    """Show a page of an ASGI app in an iframe inside a marimo notebook.

    Args:
        app: An ASGI application (FastAPI, Starlette, ...).
        page: A path such as ``"/"`` is fetched with GET and its HTML is shown;
            a string starting with ``"<"`` is shown as HTML directly.
        height: Height of the iframe in pixels.
        toolbar: Show the small toolbar with back / reload buttons and the current path.
        lifespan: Run the app's lifespan startup before the first request.

    fetch / XHR calls, same-origin links and forms, and subresources such as
    <script src>, <link> and <img> inside the page are all passed straight to ``app``
    without opening a socket.
    """
    import marimo as mo

    return mo.ui.anywidget(AsgiFrame(app, page, height=height, toolbar=toolbar, lifespan=lifespan))
