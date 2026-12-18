"""Shared Playwright harness: local HTTP server, headless Chromium and error capture."""

import contextlib
import os
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

import catalog

ROOT = Path(__file__).resolve().parents[1]
CAPTURES = ROOT / ".captures"
RUN = catalog.load_run_config(ROOT)


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@contextlib.contextmanager
def serve(directory=ROOT):
    prev = os.getcwd()
    os.chdir(directory)
    with ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler) as http:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}"
        finally:
            http.shutdown()
            os.chdir(prev)


@contextlib.contextmanager
def browser(directory=ROOT):
    with serve(directory) as url, sync_playwright() as p:
        args = [
            "--enable-unsafe-swiftshader",
            "--ignore-gpu-blocklist",
            "--disable-gpu-vsync",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
        ]
        if sys.platform == "darwin":
            args = ["--use-angle=metal"] + args
        b = p.chromium.launch(headless=True, args=args)
        try:
            yield b, url
        finally:
            b.close()


def new_page(b, width=1600, height=900, dpr=1):
    page = b.new_page(viewport={"width": width, "height": height}, device_scale_factor=dpr)
    errors = []
    warnings = []

    def on_page_error(e):
        errors.append(f"pageerror: {e}")

    def on_console(m):
        text = m.text
        if m.type == "error":
            errors.append(f"console: {text}")
        elif m.type == "warning":
            warnings.append(text)

    page.on("pageerror", on_page_error)
    page.on("console", on_console)
    page.on("requestfailed", lambda r: errors.append(f"requestfailed: {r.url}"))
    page.on("response", lambda r: errors.append(f"http {r.status}: {r.url}") if r.status >= 400 else None)
    page._voxel_errors = errors
    page._voxel_warnings = warnings
    return page


def worlds(root=ROOT):
    return catalog.world_tuples(root)


def scene_path(name, root=ROOT):
    return Path(root) / name / "index.html"


def reset_captures():
    CAPTURES.mkdir(exist_ok=True)
