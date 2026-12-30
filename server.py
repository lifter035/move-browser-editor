#!/usr/bin/env python3
"""move-browser-editor. Runs on this computer and talks to the Move over SSH."""
import argparse, atexit, hashlib, json, re, shlex, shutil, subprocess, tarfile, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import song
from urllib.parse import parse_qs

HERE = Path(__file__).resolve().parent
ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
NAME = re.compile(r'(?!\.)[^/\\:*?"<>|\x00-\x1f\x7f]{1,60}')
ACTS = ("go", "stop", "empty", "delete", "undelete", "paste", "unpaste", "play", "halt", "open", "copyset")  # dropset only through Move.drop
BACKUP = re.compile(r"\d{8}-\d{6}-[0-9a-f]{8}\.abl")
LONGEST = 16 * 4 * 99  # beats: more than 16 bars in any time signature
PAGE = {"/app.js": "text/javascript", "/notes.js": "text/javascript", "/tools.js": "text/javascript"}


def setting(act, v):
    """The value of an act that has one, checked."""
    def number(x, lo, hi):
        if not lo <= song._num(x, "value") <= hi:
            raise song.EditError("Invalid value")
        return x
    if act in ("column", "mute", "solo"):
        return bool(v)
    if act == "volume":
        return number(v, -70, 6)
    if act == "tempo":
        return round(number(v, 20, 999), 1)
    if act == "groove":
        return round(number(v, 0, 130))
    if act == "pads":
        if not v or len(v) > 16 or any(len(x) != 2 or x[0] not in range(36, 52) for x in v):
            raise song.EditError("Invalid pads")
        return [[p, bool(on)] for p, on in v]
    if act == "hear":
        return [int(number(v[0], 0, 127)), int(number(v[1], 1, 127))]
    if act == "key":
        root, scale, index = v
        if not isinstance(scale, str) or not 0 < len(scale) < 24:
            raise song.EditError("Invalid scale")
        return [int(number(root, 0, 11)), scale, int(number(index, 0, 99))]
    raise song.EditError("Invalid action")


class MoveError(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


def sha(b):
    return hashlib.sha256(b).hexdigest()


class Move:
    def __init__(self, host, root, backups):
        self.host, self.root, self.backups = host, root, backups
        self.script = (HERE / "device.py").read_text()
        self.lock = threading.Lock()
        self.cache = {}  # (set id, sha) -> original bytes the browser is editing
        self.ctl = tempfile.mkdtemp(prefix="mved", dir="/tmp")
        atexit.register(self.close)

    def _ssh(self, *args):
        return ["ssh", "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", "-o", "ControlMaster=auto",
                "-o", "ControlPath=%s/s" % self.ctl, "-o", "ControlPersist=120", *args]

    def close(self):
        subprocess.run(self._ssh("-O", "exit", self.host), capture_output=True)
        shutil.rmtree(self.ctl, ignore_errors=True)

    def call(self, *args, data=b""):
        return self.remote(self.script, args[0], self.root, *args[1:], data=data)

    def remote(self, script, *args, data=b""):
        remote = " ".join(shlex.quote(a) for a in ("python3", "-I", "-c", script) + args)
        try:
            p = subprocess.run(self._ssh(self.host, remote), input=data, capture_output=True, timeout=40)
        except subprocess.TimeoutExpired:
            raise MoveError("The Move did not answer in time.")
        if p.returncode == 255:
            raise MoveError("Can't reach the Move over SSH. Check that it is on and the USB cable is connected.")
        if p.returncode:
            raise MoveError("The Move reported an error: " + p.stderr.decode(errors="replace").strip()[-300:])
        return p.stdout

    def sets(self):
        return json.loads(self.call("list"))["sets"]

    def find(self, set_id):
        for s in self.sets():
            if s["id"] == set_id:
                return s
        raise MoveError("That set is no longer on the Move.")

    def load(self, set_id):
        info = self.find(set_id)
        raw = self.call("read", set_id, info["name"])
        doc = json.loads(raw)
        with self.lock:
            self.cache[(set_id, sha(raw))] = raw
        return {**song.summarize(doc), "id": set_id, "name": info["name"], "open": info["open"],
                "cloud": info["cloud"], "sha": sha(raw), "backups": self.list_backups(set_id)}

    def list_backups(self, set_id):
        d = self.backups / set_id
        return sorted((p.name for p in d.glob("*.abl")), reverse=True) if d.is_dir() else []

    def _write(self, set_id, base, new):
        info = self.find(set_id)
        f = self._backup(set_id, base)
        r = json.loads(self.call("save", set_id, info["name"], sha(base), sha(new), data=new))
        if "error" in r:
            f.unlink()  # the original is still on the Move
            raise MoveError(r["error"], r.get("code"))
        if sha(self.call("read", set_id, info["name"])) != sha(new):
            raise MoveError("The set on the Move doesn't match what was sent. Your backup is " + str(f))

    def _backup(self, set_id, data):
        d = self.backups / set_id
        d.mkdir(parents=True, exist_ok=True)
        f = d / ("%s-%s.abl" % (time.strftime("%Y%m%d-%H%M%S"), sha(data)[:8]))
        f.write_bytes(data)
        if f.read_bytes() != data:
            raise MoveError("The backup could not be verified. Nothing was saved.")
        return f

    def save(self, set_id, base_sha, edits):
        with self.lock:
            base = self.cache.get((set_id, base_sha))
        info = self.find(set_id)
        current = self.call("read", set_id, info["name"])
        if base is None and sha(current) == base_sha:
            base = current  # the server was restarted, but the set is still the one being edited
        if base is None:
            raise MoveError("The set changed on the Move after the editor was restarted. Reload it before saving.", "changed")
        if current != base:
            # Move rewrites a set when you leave it. If the edited clips are the same, build on its version.
            if not song.same_clips(json.loads(base), json.loads(current), edits):
                raise MoveError("The clips you edited also changed on the Move, so saving would overwrite that. Reload the set first.", "changed")
            base = current
        if info["open"]:
            raise MoveError("This set is open on the Move, so a saved file would be overwritten.", "open")
        self._write(set_id, base, song.dumps(song.apply_edits(json.loads(base), edits)))
        return self.load(set_id)

    def rename(self, set_id, name):
        name, info = name.strip(), self.find(set_id)
        if not NAME.fullmatch(name) or len(name.encode()) > 200:
            raise MoveError('A name can have up to 60 characters, doesn\'t start with a dot, and can\'t have any of / \\ : * ? " < > |')
        if info["cloud"] not in (None, "notSynced"):
            raise MoveError("This set is synced with Ableton Cloud. Rename it in Move Manager instead.")
        if name != info["name"]:
            r = json.loads(self.call("rename", set_id, info["name"], name))
            if "error" in r:
                raise MoveError(r["error"])
        return {"name": name}

    def keep(self, set_id):
        """Before a set is deleted: all of its folder, in one file on this computer."""
        info = self.find(set_id)
        if info["open"]:
            raise MoveError("This set is open on the Move. Open another one first.")
        if info["cloud"] not in (None, "notSynced"):
            raise MoveError("This set is synced with Ableton Cloud. Delete it on the Move or in Move Manager instead.")
        data, want = self.call("pack", set_id, info["name"]), self.call("read", set_id, info["name"])
        self._backup(set_id, want)
        f = self.backups / set_id / ("%s-%s.tar" % (time.strftime("%Y%m%d-%H%M%S"), sha(data)[:8]))
        f.write_bytes(data)
        try:
            with tarfile.open(f) as t:
                ok = t.extractfile("%s/Song.abl" % info["name"]).read() == want
        except (tarfile.TarError, KeyError, AttributeError):
            ok = False
        if not ok:
            raise MoveError("The backup could not be verified. Nothing was deleted.")
        return {"backup": str(f)}

    def restore(self, set_id, name):
        if not BACKUP.fullmatch(name) or name not in self.list_backups(set_id):
            raise MoveError("No such backup.")
        new = (self.backups / set_id / name).read_bytes()
        current = self.call("read", set_id, self.find(set_id)["name"])
        self._write(set_id, current, new)
        return self.load(set_id)


class Live:
    """One SSH session running live.py while a browser is watching."""
    def __init__(self, move):
        self.move, self.cond = move, threading.Condition()
        self.proc, self.state, self.seq, self.watchers = None, {}, 0, 0
        self.owner = None  # the tab that last took control
        self.clip = None  # (number, notes) last sent by the Editor Link module
        self.script = (HERE / "live.py").read_text()

    def _publish(self, state):
        with self.cond:
            self.state, self.seq = state, self.seq + 1
            self.cond.notify_all()

    def _send(self, msg):
        p = self.proc
        if p and p.poll() is None:
            try:
                p.stdin.write(json.dumps(msg).encode() + b"\n")
                p.stdin.flush()
                return True
            except OSError:
                pass
        return False

    def _read(self, p):
        for line in p.stdout:
            try:
                msg = json.loads(line)
                if "clip" in msg:
                    with self.cond:
                        self.clip = ((self.clip or (0,))[0] + 1, msg["clip"])
                else:
                    self._publish(msg)
            except ValueError:
                pass
        p.wait()
        if self.proc is p and "error" not in self.state:
            self._publish({"error": "Lost the live connection to the Move."})

    def _beat(self, p):
        while p.poll() is None:
            time.sleep(1)
            with self.cond:
                if self.proc is p:
                    self._send({})

    def watch(self):
        with self.cond:
            self.watchers += 1
            if not self.proc or self.proc.poll() is not None:
                remote = " ".join(shlex.quote(a) for a in ("python3", "-I", "-u", "-c", self.script))
                self.state, self.clip = {}, None
                # Its own connection: a large save on the shared one must not delay notes.
                self.proc = subprocess.Popen(
                    ["ssh", "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", "-o", "ServerAliveInterval=2",
                     "-o", "ControlPath=none", self.move.host, remote],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE)
                for f in (self._read, self._beat):
                    threading.Thread(target=f, args=(self.proc,), daemon=True).start()

    def unwatch(self, client):
        with self.cond:
            self.watchers -= 1
            if not self.watchers:
                self.stop()
            elif self.owner == client:
                self._send({"watch": None})

    def stop(self):
        p, self.proc = self.proc, None
        if p:
            try:
                p.stdin.close()  # live.py lets go of what it holds and exits
            except OSError:
                pass

    def steps(self, body):
        def clip(c):
            if c["track"] not in (0, 1, 2, 3) or c["slot"] not in range(8):
                raise song.EditError("Invalid clip")
            return {"track": c["track"], "slot": c["slot"]}

        def loop(p):
            start, end = (song._num(t, "loop") for t in p["loop"])
            if not 0 <= start < end <= LONGEST:
                raise song.EditError("Invalid loop")
            return [start, end]
        if "cancel" in body:
            msg = {"cancel": True}
        elif "press" in body:
            p = body["press"]
            if not isinstance(p["id"], int):
                raise song.EditError("Invalid change")
            msg = {**clip(p), "id": p["id"]}
            if "act" in p:
                about = p["act"] in ("open", "copyset", "dropset")
                if about and not ID.fullmatch(p["set"]):
                    raise song.EditError("Invalid action")
                if p["act"] == "dropset":
                    self.move.keep(p["set"])
                elif p["act"] not in ACTS:
                    msg["value"] = setting(p["act"], p.get("value"))
                msg.update(act=p["act"], **({"set": p["set"]} if about else {}))
                if p["act"] == "paste":
                    track, slot = p["from"]
                    msg["from"] = list(clip({"track": track, "slot": slot}).values())
                    if msg["from"] == [msg["track"], msg["slot"]]:
                        raise song.EditError("Invalid clip")
            elif "loop" in p and "ops" not in p:
                msg["loop"] = loop(p)
            elif "undouble" in p:
                end = song._num(p["undouble"], "loop")
                if not 0 < end <= LONGEST:
                    raise song.EditError("Invalid loop")
                msg["undouble"] = end
            elif "double" in p or "dup" in p:
                msg["double" if "double" in p else "dup"] = True
            elif "ops" in p or "rewind" in p:
                def check(n, least):
                    pitch, t, d, v = (song._num(x, "note") for x in n)
                    if pitch not in range(128) or not least <= t < LONGEST or not 0 < d <= LONGEST or not 0 < v <= 127:
                        raise song.EditError("Invalid note")
                if "rewind" in p:
                    notes, ends = p["rewind"]
                    for n in notes:
                        check(n, -1)
                    if len(notes) > 1024:
                        raise song.EditError("Invalid change")
                    msg["rewind"] = [notes, loop({"loop": ends})]
                if "ops" in p:
                    for op in p["ops"]:
                        if len(op) != 2 or not any(op):
                            raise song.EditError("Invalid change")
                        for n in filter(None, op):
                            check(n, 0)
                    if not 0 < len(p["ops"]) <= 256:
                        raise song.EditError("Invalid change")
                    msg.update(ops=p["ops"], **({"loop": loop(p)} if "loop" in p else {}), **({"bare": True} if p.get("bare") else {}))
            else:
                if not 0 < len(p["hits"]) <= 256 or any(
                        len(h) != 2 or h[0] not in range(36, 52) or not 0 <= song._num(h[1], "step") < LONGEST for h in p["hits"]):
                    raise song.EditError("Invalid steps")
                msg["hits"] = p["hits"]
            msg = {"press": msg}
        else:
            msg = {"watch": body["watch"] and clip(body["watch"])}
        with self.cond:
            if not self._send(msg) and body.get("watch") is not None:
                raise MoveError("Not connected to the Move.")
            if "press" in msg and not (self.proc and self.proc.poll() is None):
                raise MoveError("Not connected to the Move.")


def page_version():
    return sha(b"".join((HERE / "static" / n).read_bytes() for n in ("index.html", *(f[1:] for f in PAGE))))[:12]


def handler(move, live, port):
    hosts = {"localhost:%d" % port, "127.0.0.1:%d" % port}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, status, body, ctype="application/json"):
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def route(self, fn):
            # Blocks other websites from reaching this server through the browser.
            if self.headers.get("Host") not in hosts:
                return self.send(403, {"error": "Forbidden"})
            try:
                fn()
            except (MoveError, song.EditError) as e:
                self.send(409, {"error": str(e), "code": getattr(e, "code", None)})
            except (KeyError, ValueError, TypeError) as e:
                self.send(400, {"error": "Bad request or unreadable set: %s" % e})

        def do_GET(self):
            self.route(self._get)

        def _get(self):
            if self.path == "/":
                return self.send(200, (HERE / "static/index.html").read_bytes().replace(b"{{version}}", page_version().encode()), "text/html; charset=utf-8")
            if self.path in PAGE:
                return self.send(200, (HERE / "static" / self.path[1:]).read_bytes(), PAGE[self.path] + "; charset=utf-8")
            if self.path == "/api/sets":
                return self.send(200, move.sets())
            if self.path.partition("?")[0] == "/api/live":
                return self._events(parse_qs(self.path.partition("?")[2]))
            m = re.fullmatch(r"/api/sets/([0-9a-f-]+)", self.path)
            if m and ID.fullmatch(m[1]):
                return self.send(200, move.load(m[1]))
            self.send(404, {"error": "Not found"})

        def _events(self, query):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if query.get("v") != [page_version()]:
                # Without this an old tab keeps working on old rules and its edits go nowhere.
                msg = {"error": "The editor was updated. Reload this page."}
                return self.wfile.write(b"data: " + json.dumps(msg).encode() + b"\n\n")
            client = query.get("c", [""])[0]
            live.watch()
            seen, clip = 0, None
            try:
                while True:
                    with live.cond:
                        live.cond.wait_for(lambda: live.seq != seen, timeout=2)
                        seen, state = live.seq, live.state
                        if live.clip and live.clip[0] != clip:
                            clip, state = live.clip[0], {**state, "clip": live.clip[1]}
                    self.wfile.write(b"data: " + json.dumps(state).encode() + b"\n\n")
                    if "error" in state:
                        return
            except OSError:
                pass
            finally:
                live.unwatch(client)

        def do_POST(self):
            self.route(self._post)

        def _post(self):
            if self.headers.get("Content-Type") != "application/json":
                return self.send(415, {"error": "JSON only"})
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size < 20_000_000:
                return self.send(413, {"error": "Too large"})
            body = json.loads(self.rfile.read(size))
            if self.path == "/api/live":
                if body.get("watch"):
                    live.owner = body.get("client")
                elif live.owner != body.get("client") and "press" not in body and "cancel" not in body:
                    return self.send(200, {})  # another tab is in control
                live.steps(body)
                return self.send(200, {})
            m = re.fullmatch(r"/api/sets/([0-9a-f-]+)/(save|restore|rename)", self.path)
            if not m or not ID.fullmatch(m[1]):
                return self.send(404, {"error": "Not found"})
            if m[2] == "rename":
                return self.send(200, move.rename(m[1], body["name"]))
            if m[2] == "save":
                return self.send(200, move.save(m[1], body["sha"], body["edits"]))
            self.send(200, move.restore(m[1], body["backup"]))

    return H


def main():
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--host", default="movedevice", help="SSH host (default: movedevice from ~/.ssh/config)")
    a.add_argument("--port", type=int, default=8765)
    a.add_argument("--sets-root", default="/data/UserData/UserLibrary/Sets")
    a.add_argument("--backups", type=Path, default=HERE / "backups")
    o = a.parse_args()
    move = Move(o.host, o.sets_root, o.backups)
    live = Live(move)
    atexit.register(live.stop)
    srv = ThreadingHTTPServer(("127.0.0.1", o.port), handler(move, live, o.port))
    print("move-browser-editor: http://localhost:%d" % o.port, flush=True)
    srv.daemon_threads = True
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
