import hmac
import json
import os
import pty
import select
import struct
import subprocess
import sys
import termios
import fcntl
from pathlib import Path

from flask import Flask, redirect, request, session, url_for, render_template_string
from flask_sock import Sock
from werkzeug.middleware.proxy_fix import ProxyFix

BASE_DIR = Path(__file__).resolve().parent
MANAGER = BASE_DIR / "root_fixed.py"

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.secret_key = os.environ.get("SECRET_KEY")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE="Lax",
)
sock = Sock(app)

PASSWORD = os.environ.get("TERMINAL_PASSWORD")
if not app.secret_key or not PASSWORD:
    raise RuntimeError(
        "Set both SECRET_KEY and TERMINAL_PASSWORD in Heroku Config Vars."
    )
if not MANAGER.is_file():
    raise RuntimeError("root_fixed.py is missing. Keep it beside app.py.")


LOGIN_PAGE = r"""
<!doctype html>
<html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Private Web Terminal</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#0b1020;color:#e5e7eb;
font:16px system-ui;display:grid;min-height:100vh;place-items:center}
main{width:min(92%,390px);background:#151d30;padding:26px;border:1px solid #29344d;
border-radius:16px}h2{margin-top:0}input,button{width:100%;padding:13px;margin-top:12px;
border-radius:9px;border:1px solid #3a4763;font-size:16px}
input{background:#0b1020;color:white}button{background:#2563eb;color:white;border:0;
font-weight:700}p{color:#aab6cc;font-size:13px}
</style></head><body><main>
<h2>🔐 Private Web Terminal</h2>
<p>Enter your terminal password to continue.</p>
<form method="post"><input name="password" type="password" placeholder="Terminal password"
required autofocus><button type="submit">Open Terminal</button></form>
</main></body></html>
"""

TERMINAL_PAGE = r"""
<!doctype html>
<html><head>
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>Heroku Web Terminal</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/xterm@5.3.0/css/xterm.css">
<style>
*{box-sizing:border-box}html,body{height:100%;margin:0;background:#080d18;color:#e5e7eb;
font-family:system-ui}header{height:52px;display:flex;align-items:center;justify-content:space-between;
padding:0 12px;background:#111a2b;border-bottom:1px solid #26334b}
header strong{font-size:14px}header form{margin:0}button{border:0;border-radius:7px;
padding:8px 12px;background:#263653;color:white}#terminal{height:calc(100% - 52px);padding:8px}
#status{font-size:11px;color:#91a4c4;margin-left:8px}
</style></head><body>
<header><div><strong>PRoot VPS · Web Terminal</strong><span id="status">Connecting…</span></div>
<form method="post" action="/logout"><button>Logout</button></form></header>
<div id="terminal"></div>
<script src="https://cdn.jsdelivr.net/npm/xterm@5.3.0/lib/xterm.js"></script>
<script src="https://cdn.jsdelivr.net/npm/xterm-addon-fit@0.8.0/lib/xterm-addon-fit.js"></script>
<script>
const term = new Terminal({
  cursorBlink:true, convertEol:true, scrollback:3000,
  fontSize:14, theme:{background:"#080d18",foreground:"#e5e7eb"}
});
const fit = new FitAddon.FitAddon();
term.loadAddon(fit);
term.open(document.getElementById("terminal"));
fit.fit();
term.focus();

const scheme = location.protocol === "https:" ? "wss://" : "ws://";
const ws = new WebSocket(scheme + location.host + "/terminal");
const status = document.getElementById("status");
ws.onopen = () => {
  status.textContent = "Connected";
  fit.fit();
  ws.send(JSON.stringify({type:"resize",cols:term.cols,rows:term.rows}));
};
ws.onmessage = e => term.write(e.data);
ws.onclose = () => { status.textContent = "Disconnected"; term.write("\r\n\r\n[Connection closed]\r\n"); };
ws.onerror = () => { status.textContent = "Connection error"; };
term.onData(data => { if(ws.readyState === WebSocket.OPEN) ws.send(data); });
window.addEventListener("resize", () => {
  fit.fit();
  if(ws.readyState === WebSocket.OPEN)
    ws.send(JSON.stringify({type:"resize",cols:term.cols,rows:term.rows}));
});
term.write("Starting your Python VPS Manager…\r\n");
</script></body></html>
"""


@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        supplied = request.form.get("password", "")
        if hmac.compare_digest(supplied, PASSWORD):
            session["authenticated"] = True
            return redirect(url_for("index"))
        return render_template_string(LOGIN_PAGE), 401
    if not session.get("authenticated"):
        return render_template_string(LOGIN_PAGE)
    return render_template_string(TERMINAL_PAGE)


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@sock.route("/terminal")
def terminal(ws):
    if not session.get("authenticated"):
        ws.close()
        return

    # Prevent another website from opening a terminal using your logged-in cookie.
    from urllib.parse import urlparse
    origin = request.headers.get("Origin", "")
    origin_host = (urlparse(origin).hostname or "").lower()
    request_host = request.host.split(":")[0].lower()
    if not origin_host or origin_host != request_host:
        app.logger.warning("WebSocket origin rejected: %r vs %r", origin, request.host)
        ws.close()
        return

    master_fd, slave_fd = pty.openpty()
    process = None
    try:
        env = os.environ.copy()
        env["TERM"] = "xterm-256color"
        env["HOME"] = str(BASE_DIR)
        process = subprocess.Popen(
            [sys.executable, "-u", str(MANAGER)],
            cwd=str(BASE_DIR),
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            env=env,
            close_fds=True,
            start_new_session=True,
        )
        os.close(slave_fd)
        slave_fd = -1

        while True:
            if process.poll() is not None:
                # Drain any remaining terminal output before closing.
                ready, _, _ = select.select([master_fd], [], [], 0.1)
                if not ready:
                    break

            try:
                incoming = ws.receive(timeout=0.02)
            except (TimeoutError, OSError):
                incoming = ""

            if incoming is None:
                # simple-websocket returns None when the receive timeout expires.
                # That is not a disconnect; keep the PTY session alive.
                if not ws.connected:
                    break
                incoming = ""

            if incoming:
                try:
                    payload = json.loads(incoming)
                    if isinstance(payload, dict) and payload.get("type") == "resize":
                        cols = max(20, min(300, int(payload.get("cols", 80))))
                        rows = max(5, min(100, int(payload.get("rows", 24))))
                        size = struct.pack("HHHH", rows, cols, 0, 0)
                        fcntl.ioctl(master_fd, termios.TIOCSWINSZ, size)
                        continue
                except (ValueError, TypeError, json.JSONDecodeError):
                    pass
                os.write(master_fd, incoming.encode("utf-8", errors="replace"))

            ready, _, _ = select.select([master_fd], [], [], 0.02)
            if ready:
                try:
                    output = os.read(master_fd, 4096)
                except OSError:
                    break
                if not output:
                    break
                ws.send(output.decode("utf-8", errors="replace"))

    except Exception:
        app.logger.exception("Web terminal WebSocket crashed")
        try:
            ws.send("\\r\\n[Terminal server error. Check Heroku logs.]\\r\\n")
        except Exception:
            pass
    finally:
        if slave_fd >= 0:
            os.close(slave_fd)
        try:
            os.close(master_fd)
        except OSError:
            pass
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
