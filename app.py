import os
import mutagen.id3 as id3
from flask import Flask, request, jsonify, send_file, send_from_directory, abort
from mutagen.id3 import ID3, ID3NoHeaderError, APIC, COMM, USLT, TXXX
from mutagen.mp3 import MP3
import io
import threading

ROOT = os.path.realpath(os.environ.get("MUSIC_DIR", "/music"))
app = Flask(__name__, static_folder="static")
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024

TEXT = {
    "title": "TIT2", "artist": "TPE1", "album": "TALB", "albumartist": "TPE2",
    "date": "TDRC", "track": "TRCK", "disc": "TPOS", "genre": "TCON", "composer": "TCOM",
    "grouping": "TIT1", "bpm": "TBPM", "publisher": "TPUB",
}


def safe(rel):
    p = os.path.realpath(os.path.join(ROOT, (rel or "").lstrip("/")))
    if p != ROOT and not p.startswith(ROOT + os.sep):
        abort(400, "Path outside music folder")
    return p


def load(p):
    try:
        return ID3(p)
    except ID3NoHeaderError:
        return ID3()


def relpath(p):
    return os.path.relpath(p, ROOT).replace(os.sep, "/") if p != ROOT else ""


INDEX, SCAN, LOCK = {}, {"running": False, "done": 0, "ready": False}, threading.Lock()


def row(p):
    t = load(p)
    g = lambda f: "; ".join(map(str, t[f].text)) if f in t else ""
    r = {k: g(TEXT[k]) for k in ("title", "artist", "album", "albumartist", "track", "disc")}
    r.update(path=relpath(p), name=os.path.basename(p), year=g("TDRC")[:4],
             genres=t["TCON"].genres if "TCON" in t else [], has_cover=bool(t.getall("APIC")))
    r["size"] = os.path.getsize(p)
    try:
        r["length"] = round(MP3(p).info.length)
    except Exception:
        r["length"] = 0
    return r


def scan():
    seen = set()
    try:
        for base, dirs, names in os.walk(ROOT):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for n in names:
                if n.startswith(".") or not n.lower().endswith(".mp3"):
                    continue
                p = os.path.join(base, n)
                try:
                    r = row(safe(relpath(p)))
                except Exception:
                    r = {"path": relpath(p), "name": n, "genres": []}
                INDEX[r["path"]] = r
                seen.add(r["path"])
                SCAN["done"] = len(seen)
        for k in set(INDEX) - seen:
            INDEX.pop(k, None)
        SCAN["ready"] = True
    finally:
        SCAN["running"] = False


def start_scan():
    with LOCK:
        if not SCAN["running"]:
            SCAN.update(running=True, done=0)
            threading.Thread(target=scan, daemon=True).start()


@app.get("/api/library")
def library():
    if request.args.get("rescan") or not (SCAN["ready"] or SCAN["running"]):
        start_scan()
    return jsonify(**SCAN, tracks=[] if SCAN["running"] else list(INDEX.values()))


def read_tags(p):
    t = load(p)
    d = {k: ("; ".join(map(str, t[f].text)) if f in t else "") for k, f in TEXT.items()}
    c = t.getall("COMM")
    d["comment"] = str(c[0].text[0]) if c and c[0].text else ""
    u = t.getall("USLT")
    d["lyrics"] = u[0].text if u else ""
    d["custom"] = {f.desc: "; ".join(f.text) for f in t.getall("TXXX")}
    d["has_cover"] = bool(t.getall("APIC"))
    frames = []
    for f in t.values():
        try:
            txt = f"{f.mime}, {len(f.data) // 1024} KB" if f.FrameID == "APIC" else str(f)[:120]
        except Exception:
            txt = "(binary)"
        frames.append({"id": f.FrameID, "text": txt})
    d["frames"] = frames
    try:
        i = MP3(p).info
        d["info"] = {"length": round(i.length), "bitrate": i.bitrate // 1000, "size": os.path.getsize(p)}
    except Exception:
        d["info"] = {}
    return d


@app.get("/")
def index():
    return send_from_directory("static", "index.html")


@app.get("/api/list")
def list_dir():
    p = safe(request.args.get("path", ""))
    if not os.path.isdir(p):
        abort(404)
    dirs, files = [], []
    for e in sorted(os.scandir(p), key=lambda e: e.name.lower()):
        if e.name.startswith("."):
            continue
        if e.is_dir():
            dirs.append({"name": e.name, "path": relpath(e.path)})
        elif e.name.lower().endswith(".mp3"):
            try:
                files.append(row(e.path))
            except Exception:
                files.append({"name": e.name, "path": relpath(e.path), "genres": []})
    return jsonify(path=relpath(p), dirs=dirs, files=files)


@app.post("/api/tags/read")
def read_many():
    return jsonify([read_tags(safe(r)) for r in request.get_json()["paths"]])


@app.post("/api/tags")
def write_tags():
    j = request.get_json()
    fields, custom, paths = j.get("fields", {}), j.get("custom"), j["paths"]
    for i, rel in enumerate(paths):
        p = safe(rel)
        t = load(p)
        for k, v in fields.items():
            if k in TEXT:
                t.delall(TEXT[k])
                if v != "":
                    t.add(getattr(id3, TEXT[k])(encoding=3, text=[x.strip() for x in v.split(";") if x.strip()] if k == "genre" else [v]))
            elif k == "comment":
                t.delall("COMM")
                if v:
                    t.add(COMM(encoding=3, lang="eng", desc="", text=[v]))
            elif k == "lyrics":
                t.delall("USLT")
                if v:
                    t.add(USLT(encoding=3, lang="eng", desc="", text=v))
        if j.get("autonumber"):
            t.delall("TRCK")
            t.add(id3.TRCK(encoding=3, text=[str(i + 1)]))
        if custom is not None:
            t.delall("TXXX")
            for d, v in custom.items():
                if d and v:
                    t.add(TXXX(encoding=3, desc=d, text=[v]))
        t.save(p, v2_version=4)
        INDEX[relpath(p)] = row(p)
    return jsonify(ok=True, count=len(paths))


@app.get("/api/cover")
def get_cover():
    t = load(safe(request.args["path"]))
    pics = t.getall("APIC")
    if not pics:
        abort(404)
    return send_file(io.BytesIO(pics[0].data), mimetype=pics[0].mime or "image/jpeg")


@app.post("/api/cover")
def set_cover():
    import json
    paths = json.loads(request.form["paths"])
    img = request.files.get("image")
    data = img.read() if img else None
    mime = None
    if data:
        if data[:3] == b"\xff\xd8\xff":
            mime = "image/jpeg"
        elif data[:8] == b"\x89PNG\r\n\x1a\n":
            mime = "image/png"
        else:
            abort(400, "Cover must be a JPEG or PNG image")
    for rel in paths:
        p = safe(rel)
        t = load(p)
        t.delall("APIC")
        if data:
            t.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data))
        t.save(p, v2_version=4)
        INDEX[relpath(p)] = row(p)
    return jsonify(ok=True, count=len(paths))


@app.post("/api/delete")
def delete_files():
    paths = [safe(r) for r in request.get_json()["paths"]]
    if any(not p.lower().endswith(".mp3") or not os.path.isfile(p) for p in paths):
        abort(400, "Only existing MP3 files can be deleted")
    for p in paths:
        os.remove(p)
        INDEX.pop(relpath(p), None)
    return jsonify(ok=True, count=len(paths))
