#!/usr/bin/env python3
"""Make docs/demo.gif: it drives mn in a headless Chrome, with real key events,
and records what is on the screen.

  docs/make_demo.py                 # Writes docs/demo.gif
  docs/make_demo.py --out /tmp/a.gif

It needs google-chrome and ffmpeg, and internet for KaTeX and highlight.js (the
saved page loads them from a CDN). It starts its own mn on a free port, with
a temporary folder of notes, so none of your notes are used or changed. Chrome
is driven over the DevTools protocol, with a small WebSocket client below, so
there is nothing to install.
"""
import argparse
import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WIDTH, HEIGHT = 1280, 760       # The window, wide enough for the contents
OUT_WIDTH = 960                 # The width of the gif

################################################################################
# A WebSocket client, enough for the DevTools protocol
################################################################################


class WebSocket:
  def __init__(self, url):
    host, rest = url[len("ws://"):].split("/", 1)
    name, port = host.split(":")
    self.sock = socket.create_connection((name, int(port)), timeout=120)
    key = base64.b64encode(os.urandom(16)).decode()
    self.sock.sendall(("GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
                       "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
                       "Sec-WebSocket-Version: 13\r\n\r\n" % (rest, host, key)).encode())
    reply = b""
    while b"\r\n\r\n" not in reply:
      reply += self.sock.recv(1)
    if b" 101 " not in reply.split(b"\r\n")[0]:
      raise RuntimeError("WebSocket refused: %r" % reply[:100])

  def read(self, n):
    data = b""
    while len(data) < n:
      chunk = self.sock.recv(n - len(data))
      if not chunk:
        raise EOFError("connection closed")
      data += chunk
    return data

  def send(self, text, opcode=0x1):
    payload = text.encode() if isinstance(text, str) else text
    header = bytearray([0x80 | opcode])
    if len(payload) < 126:
      header.append(0x80 | len(payload))
    elif len(payload) < 65536:
      header += bytes([0x80 | 126]) + struct.pack(">H", len(payload))
    else:
      header += bytes([0x80 | 127]) + struct.pack(">Q", len(payload))
    mask = os.urandom(4)
    header += mask
    self.sock.sendall(bytes(header) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

  def recv(self):
    """The next message, whole."""
    parts = []
    while True:
      b1, b2 = self.read(2)
      length = b2 & 0x7F
      if length == 126:
        length = struct.unpack(">H", self.read(2))[0]
      elif length == 127:
        length = struct.unpack(">Q", self.read(8))[0]
      data = self.read(length)
      opcode = b1 & 0x0F
      if opcode == 0x9:                      # ping
        self.send(data, 0xA)
        continue
      if opcode == 0x8:
        raise EOFError("closed by Chrome")
      parts.append(data)
      if b1 & 0x80:
        return b"".join(parts).decode()


class Chrome:
  """A headless Chrome, and the one page that is driven."""

  def __init__(self, profile):
    with socket.socket() as s:
      s.bind(("127.0.0.1", 0))
      port = s.getsockname()[1]
    self.proc = subprocess.Popen(
        ["google-chrome", "--headless=new", "--no-sandbox", "--disable-gpu",
         "--remote-debugging-port=%d" % port, "--user-data-dir=" + profile,
         "--window-size=%d,%d" % (WIDTH, HEIGHT), "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    target = None
    for _ in range(100):
      try:
        pages = json.load(urllib.request.urlopen("http://127.0.0.1:%d/json" % port))
        target = next(p for p in pages if p["type"] == "page")
        break
      except Exception:
        time.sleep(0.2)
    if not target:
      raise RuntimeError("Chrome did not start")
    self.ws = WebSocket(target["webSocketDebuggerUrl"])
    self.next_id = 0
    self.call("Page.enable")
    self.call("Emulation.setDeviceMetricsOverride", width=WIDTH, height=HEIGHT,
              deviceScaleFactor=1, mobile=False)

  def call(self, method, **params):
    self.next_id += 1
    self.ws.send(json.dumps({"id": self.next_id, "method": method, "params": params}))
    while True:
      message = json.loads(self.ws.recv())
      if message.get("id") == self.next_id:
        if "error" in message:
          raise RuntimeError("%s: %s" % (method, message["error"]))
        return message.get("result", {})

  def js(self, expression):
    result = self.call("Runtime.evaluate", expression=expression,
                       awaitPromise=True, returnByValue=True)
    if "exceptionDetails" in result:
      raise RuntimeError("%s -> %s" % (expression[:80], result["exceptionDetails"]))
    return result["result"].get("value")

  def screenshot(self):
    return base64.b64decode(self.call("Page.captureScreenshot", format="png")["data"])

  def close(self):
    self.proc.terminate()
    self.proc.wait()


################################################################################
# The demo
################################################################################

KEYS = {
    "Enter": dict(key="Enter", code="Enter", windowsVirtualKeyCode=13, text="\r"),
    "Backspace": dict(key="Backspace", code="Backspace", windowsVirtualKeyCode=8),
    "Escape": dict(key="Escape", code="Escape", windowsVirtualKeyCode=27),
}


class Demo:
  def __init__(self, chrome, base, frames_dir):
    self.chrome = chrome
    self.base = base
    self.dir = frames_dir
    self.frames = []            # (file, milliseconds)

  def snap(self, ms=100):
    """Record the screen, shown for `ms`."""
    time.sleep(0.04)
    path = os.path.join(self.dir, "f%04d.png" % len(self.frames))
    with open(path, "wb") as fp:
      fp.write(self.chrome.screenshot())
    self.frames.append((path, ms))

  def hold(self, ms):
    """Keep the last frame for `ms` more."""
    path, last = self.frames[-1]
    self.frames[-1] = (path, last + ms)

  def key(self, name, shift=False):
    spec = dict(KEYS[name])
    if shift:
      spec["modifiers"] = 8
    self.chrome.call("Input.dispatchKeyEvent", type="keyDown", **spec)
    self.chrome.call("Input.dispatchKeyEvent", type="keyUp",
                     **{k: v for k, v in spec.items() if k != "text"})

  def char(self, ch):
    spec = dict(key=ch, text=ch)
    if ch == " ":
      spec.update(code="Space", windowsVirtualKeyCode=32)
    self.chrome.call("Input.dispatchKeyEvent", type="keyDown", **spec)
    self.chrome.call("Input.dispatchKeyEvent", type="keyUp", key=ch)

  def type(self, text, every=3, ms=70):
    """Type the text, recording a frame every few characters."""
    for i, ch in enumerate(text):
      if ch == "\n":
        self.key("Enter")
      else:
        self.char(ch)
      if (i + 1) % every == 0 or i == len(text) - 1:
        self.snap(ms)

  def paste(self, text, ms=80):
    """Insert the text at once, e.g. LaTeX, that is only valid when it is whole."""
    self.chrome.call("Input.insertText", text=text)
    self.snap(ms)

  def js(self, expression):
    return self.chrome.js(expression)

  def wait(self, expression, seconds=15):
    for _ in range(int(seconds / 0.2)):
      if self.js(expression):
        return
      time.sleep(0.2)
    raise RuntimeError("Timeout: " + expression)

  def run(self):
    # 1. The list of pages is the first page, with a search
    self.chrome.call("Page.navigate", url=self.base + "/")
    self.wait("document.querySelectorAll('#notes-list li').length === 3")
    time.sleep(0.4)
    self.snap(1600)
    self.js("document.querySelector('#list-filter').focus()")
    self.type("read", every=2, ms=110)
    self.hold(700)
    for _ in range(4):
      self.key("Backspace")
    self.snap(300)
    self.js("document.querySelector('#list-new').click()")
    self.wait("document.body.classList.contains('view-note')")
    time.sleep(0.3)
    self.snap(500)

    # 2. A title, a heading by "# ", text and a list
    self.type("Kalman filter", every=2, ms=90)
    self.key("Enter")
    self.type("# Overview", every=2)
    self.key("Enter")
    self.type("The filter keeps a mean and a covariance, and $x_k$ is the state.", every=5, ms=60)
    self.hold(500)
    self.key("Enter")
    self.type("- Predict with the motion model", every=5, ms=60)
    self.key("Enter")
    self.type("Update with each measurement", every=5, ms=60)
    self.key("Enter")
    self.key("Enter")
    self.snap(500)

    # 3. Math: the LaTeX is hidden once it is done, the equation is left
    self.type("$$", every=2)
    self.key("Enter")
    self.snap(300)
    for piece in ("\\hat{x}_k", " = F\\,\\hat{x}_{k-1}",
                  " + K_k\\left(z_k - H F \\hat{x}_{k-1}\\right)"):
      self.paste(piece, 700)           # Each piece is valid LaTeX: no error shows
    self.hold(700)
    self.key("Enter", shift=True)
    self.snap(1300)

    # 4. Code, with a language that is optional
    self.type("## Implementation", every=3)
    self.key("Enter")
    self.type("```", every=3)
    self.key("Enter")
    self.js("document.activeElement.closest('.block').querySelector('.lang').focus()")
    self.type("python", every=2, ms=90)
    self.js("document.activeElement.closest('.block').querySelector('textarea').focus()")
    self.type("def predict(x, P, F, Q):\n    x = F @ x\n    P = F @ P @ F.T + Q\n    return x, P", every=7, ms=60)
    self.hold(500)
    self.key("Enter", shift=True)
    self.snap(400)

    # 5. An image: its caption is "Figure 1:" and the text, in the middle
    self.type("## Results", every=3)
    self.key("Enter")
    self.js("""(async () => {
      const c = document.createElement('canvas'); c.width = 720; c.height = 260;
      const x = c.getContext('2d'); x.fillStyle = '#fbfcfe'; x.fillRect(0, 0, 720, 260);
      x.strokeStyle = '#d0d7de'; x.lineWidth = 1;
      for (let i = 0; i <= 6; i++) { x.beginPath(); x.moveTo(40, 20 + i * 36); x.lineTo(700, 20 + i * 36); x.stroke(); }
      const curve = (f, color, width, dash) => { x.strokeStyle = color; x.lineWidth = width; x.setLineDash(dash);
        x.beginPath(); for (let i = 0; i <= 120; i++) { const t = i / 120; const px = 40 + t * 660, py = f(t);
        if (i) x.lineTo(px, py); else x.moveTo(px, py); } x.stroke(); };
      curve(t => 130 + 80 * Math.sin(t * 9) * (1 - 0.3 * t), '#30a46c', 4, []);
      curve(t => 130 + 80 * Math.sin(t * 9) * (1 - 0.3 * t) + 11 * Math.sin(t * 37), '#e5484d', 2.5, [8, 5]);
      x.setLineDash([]); x.fillStyle = '#30a46c'; x.fillRect(560, 24, 18, 5); x.fillStyle = '#e5484d'; x.fillRect(560, 44, 18, 5);
      x.fillStyle = '#57606a'; x.font = '14px sans-serif'; x.fillText('ground truth', 586, 31); x.fillText('estimate', 586, 51);
      const blob = await new Promise(r => c.toBlob(r, 'image/png'));
      const rowsNow = rows(); addImages([new File([blob], 'trajectory.png', {type: 'image/png'})], rowsNow[rowsNow.length - 1]);
    })()""")
    self.wait("!!document.querySelector('.block[data-type=image] img')")
    time.sleep(0.7)
    self.snap(900)
    self.type("Estimated path against the ground truth", every=4, ms=70)
    self.hold(1100)

    # 6. A link to another page
    self.key("Enter")
    self.type("See also [[", every=4, ms=70)
    self.hold(500)
    self.type("Read", every=2, ms=110)
    self.hold(900)
    self.key("Enter")
    self.type("for the background.", every=4, ms=70)
    self.hold(1200)

    # 7. Pages are plain HTML files, with the math and code rendered
    time.sleep(1.2)                       # Saved
    page = self.js("current")
    self.chrome.call("Page.navigate", url="%s/n/%s.html" % (self.base, page))
    self.wait("!!document.querySelector('.katex') && !!document.querySelector('code.hljs') && !!document.querySelector('.toc')", 25)
    time.sleep(0.6)
    self.snap(3200)

  def write_gif(self, out):
    listing = os.path.join(self.dir, "frames.txt")
    with open(listing, "w") as fp:
      for path, ms in self.frames:
        fp.write("file '%s'\nduration %.3f\n" % (path, ms / 1000.0))
      fp.write("file '%s'\n" % self.frames[-1][0])
    filters = ("scale=%d:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96:"
               "stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=5:"
               "diff_mode=rectangle" % OUT_WIDTH)
    # Frames of different lengths: the option is -fps_mode since ffmpeg 5.1
    help_text = subprocess.run(["ffmpeg", "-hide_banner", "-h", "full"],
                               capture_output=True, text=True).stdout
    vfr = ["-fps_mode", "vfr"] if "fps_mode" in help_text else ["-vsync", "vfr"]
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
                    "-i", listing, "-vf", filters] + vfr + ["-loop", "0", out],
                   check=True)


def seed(base):
  def request(method, path, body):
    r = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode(),
                               headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r))

  pages = [
      ("Weekly review", [{"type": "h2", "html": "This week"},
                         {"type": "todo", "html": "Write up the experiments", "checked": True},
                         {"type": "todo", "html": "Read about the smoother", "checked": False}]),
      ("Project ideas", [{"type": "bullet", "html": "A tiny visual odometry pipeline"},
                         {"type": "bullet", "html": "Notes that live in git"}]),
      ("Reading list", [{"type": "h2", "html": "Estimation"},
                        {"type": "bullet", "html": "Probabilistic Robotics"},
                        {"type": "bullet", "html": "State Estimation for Robotics"}]),
  ]
  for title, blocks in pages:
    page_id = request("POST", "/api/notes", {"title": title})["id"]
    request("PUT", "/api/notes/" + page_id, {"title": title, "blocks": blocks})
    time.sleep(0.05)       # So that they are in order, the newest first


def main():
  parser = argparse.ArgumentParser(description="Make the demo gif of mn")
  parser.add_argument("--out", default=str(ROOT / "docs" / "demo.gif"))
  args = parser.parse_args()
  for tool in ("google-chrome", "ffmpeg"):
    if not shutil.which(tool):
      sys.exit("%s is needed" % tool)

  work = tempfile.mkdtemp(prefix="mn-demo-")
  server = chrome = None
  try:
    with socket.socket() as s:
      s.bind(("127.0.0.1", 0))
      port = s.getsockname()[1]
    server = subprocess.Popen([sys.executable, str(ROOT / "mn.py"), "--notes-dir",
                               os.path.join(work, "notes"), "--port", str(port)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = "http://127.0.0.1:%d" % port
    for _ in range(50):
      try:
        urllib.request.urlopen(base + "/api/notes")
        break
      except Exception:
        time.sleep(0.1)
    seed(base)
    frames = os.path.join(work, "frames")
    os.makedirs(frames)
    chrome = Chrome(os.path.join(work, "profile"))
    demo = Demo(chrome, base, frames)
    demo.run()
    demo.write_gif(args.out)
    total = sum(ms for _, ms in demo.frames) / 1000.0
    print("%s: %d frames, %.1f s, %.1f MB" % (args.out, len(demo.frames), total,
                                              os.path.getsize(args.out) / 1e6))
  finally:
    if chrome:
      chrome.close()
    if server:
      server.terminate()
      server.wait()
    shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
  main()
