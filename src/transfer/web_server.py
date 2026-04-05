"""Flask web server for WiFi book transfer.

Provides a simple browser-based UI for uploading, downloading, and deleting
books. Intended to run as a background daemon thread.

Accessible at http://<device-ip>:8080
"""

import logging
import os
import socket
import threading
from pathlib import Path
from typing import Callable, Optional

from flask import Flask, jsonify, request, send_file, render_template_string

import config
from storage import library_db
from formats import SUPPORTED_EXTENSIONS

log = logging.getLogger(__name__)

# Inline HTML template — no external template engine needed
_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PiBook Library</title>
<style>
  body { font-family: sans-serif; max-width: 800px; margin: 2rem auto; padding: 0 1rem; background: #f5f5f5; }
  h1 { color: #222; }
  .upload-box { background: #fff; border: 2px dashed #aaa; border-radius: 8px; padding: 2rem; text-align: center; margin-bottom: 2rem; }
  .upload-box input[type=file] { display: block; margin: 1rem auto; }
  .upload-box button { background: #333; color: #fff; border: none; padding: .6rem 1.4rem; border-radius: 4px; cursor: pointer; font-size: 1rem; }
  table { width: 100%; border-collapse: collapse; background: #fff; border-radius: 8px; overflow: hidden; }
  th { background: #333; color: #fff; text-align: left; padding: .6rem 1rem; }
  td { padding: .5rem 1rem; border-bottom: 1px solid #eee; }
  tr:last-child td { border-bottom: none; }
  a { color: #0066cc; text-decoration: none; }
  .del { color: #cc2222; cursor: pointer; background: none; border: none; font-size: .9rem; }
  .formats { font-size: .8rem; color: #888; margin-top: .5rem; }
  #status { margin: .5rem 0; color: green; font-weight: bold; min-height: 1.4em; }
</style>
</head>
<body>
<h1>PiBook Library</h1>
<div class="upload-box">
  <p>Upload an ebook to transfer it to your PiBook.</p>
  <input type="file" id="file-input" multiple accept="{{ accept }}">
  <button onclick="uploadFiles()">Upload</button>
  <div id="status"></div>
  <p class="formats">Supported: {{ formats }}</p>
</div>
<table>
  <thead><tr><th>Title</th><th>Author</th><th>Format</th><th>Pages</th><th></th></tr></thead>
  <tbody id="book-table"></tbody>
</table>
<script>
async function loadBooks() {
  const res = await fetch('/api/books');
  const books = await res.json();
  const tbody = document.getElementById('book-table');
  tbody.innerHTML = '';
  books.forEach(b => {
    const tr = document.createElement('tr');

    const tdTitle = document.createElement('td');
    const a = document.createElement('a');
    a.href = '/api/download/' + b.id;
    a.textContent = b.title;
    tdTitle.appendChild(a);

    const tdAuthor = document.createElement('td');
    tdAuthor.textContent = b.author;

    const tdFormat = document.createElement('td');
    tdFormat.textContent = b.format;

    const tdPages = document.createElement('td');
    tdPages.textContent = b.total_pages;

    const tdDel = document.createElement('td');
    const btn = document.createElement('button');
    btn.className = 'del';
    btn.textContent = 'Delete';
    btn.addEventListener('click', () => deleteBook(b.id, b.title));
    tdDel.appendChild(btn);

    tr.append(tdTitle, tdAuthor, tdFormat, tdPages, tdDel);
    tbody.appendChild(tr);
  });
}

async function uploadFiles() {
  const input = document.getElementById('file-input');
  if (!input.files.length) { alert('Select a file first.'); return; }
  const status = document.getElementById('status');
  status.textContent = 'Uploading...';
  for (const file of input.files) {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch('/api/upload', { method: 'POST', body: fd });
    const data = await res.json();
    status.textContent = data.message || data.error;
  }
  loadBooks();
}

async function deleteBook(id, title) {
  if (!confirm('Delete "' + title + '"?')) return;
  const res = await fetch('/api/books/' + id, { method: 'DELETE' });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    alert('Delete failed: ' + (data.error || res.status));
  }
  await loadBooks();
}

loadBooks();
</script>
</body>
</html>
"""


def _get_local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def create_app(on_library_changed: Optional[Callable] = None) -> Flask:
    """Create the Flask application."""
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 256 * 1024 * 1024  # 256MB max upload

    exts = sorted(SUPPORTED_EXTENSIONS)
    accept = ",".join(f".{e.lstrip('.')}" for e in exts)
    formats_str = ", ".join(e.upper().lstrip(".") for e in exts)

    @app.route("/")
    def index():
        return render_template_string(_HTML, accept=accept, formats=formats_str)

    @app.route("/api/books")
    def api_books():
        books = [dict(row) for row in library_db.list_books()]
        return jsonify(books)

    @app.route("/api/upload", methods=["POST"])
    def api_upload():
        if "file" not in request.files:
            return jsonify({"error": "No file in request"}), 400

        f = request.files["file"]
        fname = f.filename or "upload"
        ext = Path(fname).suffix.lower()

        if ext not in SUPPORTED_EXTENSIONS:
            return jsonify({"error": f"Unsupported format: {ext}"}), 400

        config.BOOKS_DIR.mkdir(parents=True, exist_ok=True)
        dest = config.BOOKS_DIR / fname
        # Avoid overwriting: append a counter if needed
        counter = 1
        while dest.exists():
            stem = Path(fname).stem
            dest = config.BOOKS_DIR / f"{stem}_{counter}{ext}"
            counter += 1

        f.save(str(dest))
        log.info("Uploaded: %s", dest)

        # Rescan library
        library_db.scan_books()
        if on_library_changed:
            on_library_changed()

        return jsonify({"message": f"Uploaded: {dest.name}"}), 200

    @app.route("/api/download/<int:book_id>")
    def api_download(book_id: int):
        row = library_db.get_book(book_id)
        if not row:
            return jsonify({"error": "Not found"}), 404
        return send_file(row["path"], as_attachment=True)

    @app.route("/api/books/<int:book_id>", methods=["DELETE"])
    def api_delete(book_id: int):
        try:
            ok = library_db.delete_book(book_id)
        except Exception as e:
            log.error("Delete book id=%d failed: %s", book_id, e)
            return jsonify({"error": str(e)}), 500
        if not ok:
            return jsonify({"error": "Not found"}), 404
        if on_library_changed:
            on_library_changed()
        return jsonify({"message": "Deleted"}), 200

    return app


class WebServer:
    """Manages the Flask server in a background daemon thread."""

    def __init__(self, on_library_changed: Optional[Callable] = None):
        self._app = create_app(on_library_changed)
        self._thread: Optional[threading.Thread] = None
        self.ip = _get_local_ip()

    def start(self) -> str:
        """Start the web server. Returns the device IP address."""
        def run():
            import logging as _log
            _log.getLogger("werkzeug").setLevel(logging.WARNING)
            self._app.run(host="0.0.0.0", port=config.WEB_PORT, debug=False, use_reloader=False)

        self._thread = threading.Thread(target=run, daemon=True, name="web-server")
        self._thread.start()
        log.info("Web server started at http://%s:%d", self.ip, config.WEB_PORT)
        return self.ip
