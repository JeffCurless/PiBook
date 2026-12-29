"""Flask web server for book transfer and WiFi configuration.

Provides browser-based UIs for:
  - Uploading, downloading, and deleting books  (http://<ip>:8080/)
  - WiFi network selection and connection       (http://<ip>:8080/wifi)

Intended to run as a background daemon thread.
"""

import logging
import sqlite3
import threading
from pathlib import Path
from types import ModuleType
from typing import Callable, Optional

from flask import Flask, jsonify, request, send_file, render_template_string
from flask.typing import ResponseReturnValue

import config
from formats import SUPPORTED_EXTENSIONS
from formats.drm import DRM_MESSAGE, is_protected
from storage import library_db
from transfer.wifi_manager import get_local_ip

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
  #status .err { color: #cc2222; }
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
  const results = [];
  for (const file of input.files) {
    const line = document.createElement('div');
    try {
      const fd = new FormData();
      fd.append('file', file);
      const res = await fetch('/api/upload', { method: 'POST', body: fd });
      const data = await res.json();
      line.textContent = data.message || data.error;
      if (!res.ok) line.className = 'err';
    } catch (e) {
      line.textContent = file.name + ': upload failed.';
      line.className = 'err';
    }
    results.push(line);
    status.replaceChildren(...results);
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


_WIFI_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PiBook WiFi Setup</title>
<style>
  body { font-family: sans-serif; max-width: 600px; margin: 2rem auto; padding: 0 1rem; background: #f5f5f5; }
  h1 { color: #222; }
  .card { background: #fff; border-radius: 8px; padding: 1.5rem; margin-bottom: 1.5rem; }
  .current { font-size: .95rem; color: #333; }
  .current strong { color: #155724; }
  label { display: block; margin-bottom: .4rem; font-weight: bold; }
  select, input[type=password], input[type=text] {
    width: 100%; padding: .5rem; border: 1px solid #ccc; border-radius: 4px;
    font-size: 1rem; box-sizing: border-box; margin-bottom: 1rem;
  }
  .pw-row { display: flex; align-items: center; gap: .5rem; margin-bottom: 1rem; }
  .pw-row input { margin-bottom: 0; flex: 1; }
  .pw-row label { font-weight: normal; margin-bottom: 0; white-space: nowrap; }
  button { background: #333; color: #fff; border: none; padding: .6rem 1.4rem;
           border-radius: 4px; cursor: pointer; font-size: 1rem; }
  button:disabled { background: #999; cursor: not-allowed; }
  .status { margin-top: 1rem; padding: .75rem; border-radius: 4px; min-height: 2em; font-size: .95rem; }
  .ok   { background: #d4edda; color: #155724; }
  .err  { background: #f8d7da; color: #721c24; }
  .info { background: #d1ecf1; color: #0c5460; }
  .divider { text-align: center; color: #999; font-size: .9rem; margin: .75rem 0 1rem; }
  .hint { font-size: .82rem; color: #666; margin: -.5rem 0 1rem; }
</style>
</head>
<body>
<h1>PiBook WiFi Setup</h1>

<div class="card">
  <div class="current" id="current-info">Checking connection&hellip;</div>
</div>

<div class="card">
  <div id="saved-section" style="display:none">
    <label for="saved-network">Saved Networks</label>
    <select id="saved-network" onchange="onSavedChange()">
      <option value="">&#8212; select a saved network &#8212;</option>
    </select>
    <p class="hint" id="saved-hint" style="display:none">
      Stored credentials will be used. Enter a new password below only to update them.
    </p>
    <div class="divider" id="divider">&#8212; or connect to a new network &#8212;</div>
  </div>

  <label for="manual-ssid">Network Name (SSID)</label>
  <input type="text" id="manual-ssid" placeholder="Type SSID" oninput="onManualInput()">

  <label for="password">Password</label>
  <div class="pw-row">
    <input type="password" id="password" placeholder="Leave blank for open networks">
    <label><input type="checkbox" onchange="document.getElementById('password').type=this.checked?'text':'password'"> Show</label>
  </div>

  <button id="connect-btn" onclick="connectNetwork()">Connect</button>
  <div id="status" class="status info">Loading&hellip;</div>
</div>

<script>
let pollTimer = null;

function setStatus(msg, cls) {
  const el = document.getElementById('status');
  el.textContent = msg;
  el.className = 'status ' + cls;
}

async function loadCurrentStatus() {
  try {
    const res = await fetch('/wifi/current');
    const data = await res.json();
    const el = document.getElementById('current-info');
    if (data.connected) {
      // Network names are chosen by strangers: insert as text, never as HTML
      const name = document.createElement('strong');
      name.textContent = data.ssid;
      el.replaceChildren('Currently connected to ', name, ' \u2014 ' + data.ip);
    } else {
      el.textContent = 'Not connected.';
    }
  } catch(e) {
    document.getElementById('current-info').textContent = 'Status unavailable.';
  }
}

async function loadSavedProfiles() {
  try {
    const res = await fetch('/wifi/profiles');
    if (!res.ok) return;
    const profiles = await res.json();
    if (!profiles.length) return;
    const sel = document.getElementById('saved-network');
    profiles.forEach(name => {
      const opt = document.createElement('option');
      opt.value = name;
      opt.textContent = name;
      sel.appendChild(opt);
    });
    document.getElementById('saved-section').style.display = '';
    setStatus('Select a saved network or enter a new SSID below.', 'info');
  } catch(e) { /* saved profiles not critical */ }
}

function onSavedChange() {
  const saved = document.getElementById('saved-network').value;
  const hint = document.getElementById('saved-hint');
  if (saved) {
    document.getElementById('manual-ssid').value = '';
    hint.style.display = '';
  } else {
    hint.style.display = 'none';
  }
}

function onManualInput() {
  if (document.getElementById('manual-ssid').value) {
    document.getElementById('saved-network').value = '';
    document.getElementById('saved-hint').style.display = 'none';
  }
}

function getSsidAndMode() {
  const manual = document.getElementById('manual-ssid').value.trim();
  if (manual) return { ssid: manual, saved: false };
  const saved = document.getElementById('saved-network').value;
  if (saved) return { ssid: saved, saved: true };
  return null;
}

async function connectNetwork() {
  const sel = getSsidAndMode();
  if (!sel) {
    setStatus('Enter an SSID or select a saved network.', 'err');
    return;
  }
  const password = document.getElementById('password').value;
  document.getElementById('connect-btn').disabled = true;
  setStatus('Connecting to \u201c' + sel.ssid + '\u201d\u2026', 'info');

  try {
    if (sel.saved && !password) {
      // Use stored credentials
      await fetch('/wifi/connect-saved', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({profile: sel.ssid})
      });
    } else {
      // New credentials (new network or updating password)
      await fetch('/wifi/connect', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({ssid: sel.ssid, password: password})
      });
    }
  } catch(e) { /* ignore — server may be temporarily unreachable */ }

  // Poll /wifi/status every 2s for up to 30s
  let attempts = 0;
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    attempts++;
    try {
      const res = await fetch('/wifi/status');
      const data = await res.json();
      if (data.status === 'ok') {
        clearInterval(pollTimer);
        setStatus('\u2713 Connected to \u201c' + data.ssid + '\u201d.  New address: http://' + data.ip + ':{{ port }}/  \u2014 Reconnect your device to continue.', 'ok');
        document.getElementById('connect-btn').disabled = false;
        loadCurrentStatus();
      } else if (data.status === 'error') {
        clearInterval(pollTimer);
        setStatus('Connection failed: ' + (data.message || 'Unknown error'), 'err');
        document.getElementById('connect-btn').disabled = false;
      } else if (attempts >= 15) {
        clearInterval(pollTimer);
        setStatus('Timed out waiting for connection.', 'err');
        document.getElementById('connect-btn').disabled = false;
      }
    } catch(e) {
      if (attempts >= 3) {
        clearInterval(pollTimer);
        setStatus('Network changed. If connecting via hotspot, reconnect to your home network and check http://[new-ip]:{{ port }}/', 'info');
        document.getElementById('connect-btn').disabled = false;
      }
    }
  }, 2000);
}

loadCurrentStatus();
loadSavedProfiles();
setStatus('Enter an SSID or select a saved network below.', 'info');
</script>
</body>
</html>
"""


def create_app(  # pylint: disable=too-many-locals,too-many-statements
    on_library_changed: Optional[Callable[[], None]] = None,
    wifi_mgr: Optional[ModuleType] = None,
    on_wifi_connected: Optional[Callable[[str], None]] = None,
) -> Flask:
    """Create the Flask application."""
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 256 * 1024 * 1024  # 256MB max upload

    exts = sorted(SUPPORTED_EXTENSIONS)
    accept = ",".join(f".{e.lstrip('.')}" for e in exts)
    formats_str = ", ".join(e.upper().lstrip(".") for e in exts)

    @app.route("/")
    def index() -> ResponseReturnValue:
        """Serve the book library management HTML page."""
        return render_template_string(_HTML, accept=accept, formats=formats_str)

    @app.route("/api/books")
    def api_books() -> ResponseReturnValue:
        """Return all library books as a JSON array."""
        books = [dict(row) for row in library_db.list_books()]
        return jsonify(books)

    @app.route("/api/upload", methods=["POST"])
    def api_upload() -> ResponseReturnValue:
        """Save an uploaded book to BOOKS_DIR, rescan the library, and notify the app."""
        if "file" not in request.files:
            return jsonify({"error": "No file in request"}), 400

        f = request.files["file"]
        # The client chooses this name: drop any directories so it can't leave BOOKS_DIR
        fname = Path((f.filename or "").replace("\\", "/")).name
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
        if is_protected(str(dest)):
            dest.unlink()
            log.warning("Rejected upload %s: %s", fname, DRM_MESSAGE)
            return jsonify({"error": f"{fname}: {DRM_MESSAGE}. It was not added."}), 422
        log.info("Uploaded: %s", dest)

        # Rescan library
        library_db.scan_books()
        if on_library_changed:
            on_library_changed()

        # A file that failed to load is still listed, with no pages
        if any(row["path"] == str(dest) and not row["total_pages"] for row in library_db.list_books()):
            return jsonify({"error": f"{dest.name}: uploaded, but PiBook could not read any pages from it."}), 422
        return jsonify({"message": f"Uploaded: {dest.name}"}), 200

    @app.route("/api/download/<int:book_id>")
    def api_download(book_id: int) -> ResponseReturnValue:
        """Send the book file as a download attachment, or 404 if not found."""
        row = library_db.get_book(book_id)
        if not row:
            return jsonify({"error": "Not found"}), 404
        return send_file(row["path"], as_attachment=True)

    @app.route("/api/books/<int:book_id>", methods=["DELETE"])
    def api_delete(book_id: int) -> ResponseReturnValue:
        """Delete a book from the DB, its file from disk, and its page cache; notify the app."""
        try:
            ok = library_db.delete_book(book_id)
        except (OSError, sqlite3.Error) as e:
            log.error("Delete book id=%d failed: %s", book_id, e)
            return jsonify({"error": str(e)}), 500
        if not ok:
            return jsonify({"error": "Not found"}), 404
        if on_library_changed:
            on_library_changed()
        return jsonify({"message": "Deleted"}), 200

    # ── WiFi configuration routes ─────────────────────────────────────────

    def _wifi_unavailable() -> ResponseReturnValue:
        """Return a 503 JSON error response for when NetworkManager is not available."""
        return jsonify({"error": "NetworkManager not available"}), 503

    @app.route("/wifi")
    def wifi_page() -> ResponseReturnValue:
        """Serve the WiFi configuration HTML page, or a 503 if NetworkManager is unavailable."""
        if wifi_mgr is None or not wifi_mgr.is_available():
            return "<h2>NetworkManager not available on this device.</h2>", 503
        return render_template_string(_WIFI_HTML, port=config.WEB_PORT)

    @app.route("/wifi/current")
    def wifi_current() -> ResponseReturnValue:
        """Return current WiFi connection status as JSON."""
        if wifi_mgr is None or not wifi_mgr.is_available():
            return _wifi_unavailable()
        return jsonify(wifi_mgr.get_status())

    @app.route("/wifi/profiles")
    def wifi_profiles() -> ResponseReturnValue:
        """Return saved NetworkManager WiFi profile names as a JSON array."""
        if wifi_mgr is None or not wifi_mgr.is_available():
            return _wifi_unavailable()
        return jsonify(wifi_mgr.get_saved_profiles())

    @app.route("/wifi/scan")
    def wifi_scan() -> ResponseReturnValue:
        """Return available WiFi networks as a JSON array sorted by signal strength."""
        if wifi_mgr is None or not wifi_mgr.is_available():
            return _wifi_unavailable()
        return jsonify(wifi_mgr.scan_networks())

    @app.route("/wifi/status")
    def wifi_status() -> ResponseReturnValue:
        """Return the latest async connection attempt result as JSON."""
        if wifi_mgr is None or not wifi_mgr.is_available():
            return _wifi_unavailable()
        return jsonify(wifi_mgr.get_connect_result())

    @app.route("/wifi/connect", methods=["POST"])
    def wifi_connect() -> ResponseReturnValue:
        """Start an async connection to a new WiFi network using the provided ssid and password."""
        if wifi_mgr is None or not wifi_mgr.is_available():
            return _wifi_unavailable()
        data = request.get_json(silent=True) or {}
        ssid = str(data.get("ssid", "")).strip()
        password = str(data.get("password", ""))
        if not ssid:
            return jsonify({"error": "ssid required"}), 400

        def _on_done(new_ip: Optional[str]) -> None:
            """Stop the hotspot and notify the app when the async connection finishes."""
            if new_ip:
                wifi_mgr.stop_hotspot()
                if on_wifi_connected:
                    on_wifi_connected(new_ip)

        wifi_mgr.connect_async(ssid, password, _on_done)
        return jsonify({"status": "connecting"}), 202

    @app.route("/wifi/connect-saved", methods=["POST"])
    def wifi_connect_saved() -> ResponseReturnValue:
        """Activate a saved NetworkManager profile in the background using stored credentials."""
        if wifi_mgr is None or not wifi_mgr.is_available():
            return _wifi_unavailable()
        data = request.get_json(silent=True) or {}
        profile = str(data.get("profile", "")).strip()
        if not profile:
            return jsonify({"error": "profile required"}), 400

        def _on_done(new_ip: Optional[str]) -> None:
            """Stop the hotspot and notify the app when the async connection finishes."""
            if new_ip:
                wifi_mgr.stop_hotspot()
                if on_wifi_connected:
                    on_wifi_connected(new_ip)

        wifi_mgr.connect_saved_async(profile, _on_done)
        return jsonify({"status": "connecting"}), 202

    @app.route("/wifi/hotspot/start", methods=["POST"])
    def wifi_hotspot_start() -> ResponseReturnValue:
        """Start a WiFi hotspot via NetworkManager and return SSID, password, and URL."""
        if wifi_mgr is None or not wifi_mgr.is_available():
            return _wifi_unavailable()
        ok = wifi_mgr.start_hotspot()
        return jsonify({
            "ok": ok,
            "ssid": wifi_mgr.HOTSPOT_SSID,
            "password": wifi_mgr.HOTSPOT_PASSWORD,
            "url": f"http://{wifi_mgr.HOTSPOT_IP}:{config.WEB_PORT}/wifi",
        })

    @app.route("/wifi/hotspot/stop", methods=["POST"])
    def wifi_hotspot_stop() -> ResponseReturnValue:
        """Tear down the PiBook WiFi hotspot and remove its NetworkManager profile."""
        if wifi_mgr is None or not wifi_mgr.is_available():
            return _wifi_unavailable()
        ok = wifi_mgr.stop_hotspot()
        return jsonify({"ok": ok})

    return app


class WebServer:  # pylint: disable=too-few-public-methods
    """Manages the Flask server in a background daemon thread."""

    def __init__(
        self,
        on_library_changed: Optional[Callable[[], None]] = None,
        wifi_mgr: Optional[ModuleType] = None,
        on_wifi_connected: Optional[Callable[[str], None]] = None,
    ) -> None:
        """Create the Flask app and resolve the local IP; call start() to begin serving."""
        self._app = create_app(on_library_changed, wifi_mgr, on_wifi_connected)
        self._thread: Optional[threading.Thread] = None
        self.ip = get_local_ip()

    def start(self) -> str:
        """Start the web server. Returns the device IP address."""
        def run() -> None:
            """Suppress werkzeug request logs and start Flask's WSGI server on all interfaces."""
            logging.getLogger("werkzeug").setLevel(logging.WARNING)
            self._app.run(host="0.0.0.0", port=config.WEB_PORT, debug=False, use_reloader=False)

        self._thread = threading.Thread(target=run, daemon=True, name="web-server")
        self._thread.start()
        log.info("Web server started at http://%s:%d", self.ip, config.WEB_PORT)
        return self.ip
