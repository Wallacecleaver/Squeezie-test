import hmac, json, os, re, secrets, shutil, textwrap, subprocess, threading, time, uuid
from pathlib import Path
from urllib.parse import urlencode
import requests
from flask import Flask, abort, jsonify, redirect, request, send_from_directory, session
import clips

DATA = Path("data"); SRC = DATA / "sources"; OUT = DATA / "clips"
for d in (SRC, OUT): d.mkdir(parents=True, exist_ok=True)
DB, TOK = DATA / "db.json", DATA / "tiktok.json"
PASSWORD = os.environ["DASH_PASSWORD"]
CONF, TAGS = DATA / "config.json", DATA / "tags.txt"
FONT = os.getenv("FONT", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
STOP = {"avec","dans","pour","cette","clip","video","vidéo","redif","live","quand","mais","plus","tout","elle","nous","vous","sont","fait"}

def hashtags(titre):
    base = TAGS.read_text() if TAGS.exists() else "#fyp #pourtoi #twitchfr #clip"
    mots = [w for w in re.findall(r"[^\W\d_]{4,}", titre.lower()) if w not in STOP]
    tags = re.findall(r"#\w+", base) + ["#" + w for w in mots]
    return " ".join(list(dict.fromkeys(tags))[:8])
BASE = os.getenv("BASE_URL", "http://localhost:8000").rstrip("/")
API = "https://open.tiktokapis.com/v2"

app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]
app.config.update(SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SECURE=BASE.startswith("https"),
                  MAX_CONTENT_LENGTH=4 * 1024**3)
lock = threading.Lock()
job = {"running": False, "msg": ""}

def read(path, default):
    return json.loads(path.read_text()) if path.exists() else default

def conf():
    c = read(CONF, {})
    return (c.get("key") or os.getenv("TIKTOK_CLIENT_KEY", ""),
            c.get("secret") or os.getenv("TIKTOK_CLIENT_SECRET", ""))

def change(fn):
    with lock:
        db = read(DB, {})
        fn(db)
        DB.write_text(json.dumps(db))

@app.before_request
def guard():
    if request.path in ("/", "/api/login") or request.path.startswith("/static/"):
        pass
    elif not session.get("ok"):
        abort(401)
    if request.method != "GET" and request.headers.get("X-Dash") != "1":
        abort(403)

@app.get("/")
def home():
    return send_from_directory("static", "index.html")

@app.post("/api/login")
def login():
    time.sleep(1)  # freine les essais en rafale
    if not hmac.compare_digest(request.json.get("password", "").encode(), PASSWORD.encode()):
        abort(401)
    session["ok"] = True
    return jsonify(ok=True)

@app.get("/api/state")
def state():
    return jsonify(clips=read(DB, {}), job=job, connected=TOK.exists())

def generate(source, nb, duree):
    try:
        job["msg"] = "Analyse de l'audio…"
        debuts = clips.meilleurs_moments(clips.volume_par_seconde(str(source)), nb, duree)
        for n, d in enumerate(debuts, 1):
            job["msg"] = f"Encodage {n}/{len(debuts)}…"
            cid = uuid.uuid4().hex[:10]
            clips.exporter(str(source), d, duree, OUT / f"{cid}.mp4")
            change(lambda db: db.update({cid: {"titre": f"Clip {n} · {source.stem[11:]}", "tags": hashtags(source.stem[11:].replace("_", " ")),
                   "debut": d, "statut": "à publier", "date": time.time()}}))
        job["msg"] = "Terminé"
    except BaseException as e:  # clips.py utilise sys.exit
        job["msg"] = f"Erreur : {e}"
    finally:
        source.unlink(missing_ok=True)
        job["running"] = False

@app.post("/api/generate")
def start():
    f = request.files["video"]
    nb = min(max(int(request.form.get("nb", 5)), 1), 20)
    duree = min(max(int(request.form.get("duree", 70)), 15), 600)
    with lock:
        if job["running"]:
            return jsonify(error="Un traitement est déjà en cours"), 409
        job.update(running=True, msg="Réception…")
    name = Path(f.filename or "video").name.replace(" ", "_")[-80:]
    source = SRC / f"{uuid.uuid4().hex[:10]}_{name}"
    f.save(source)
    threading.Thread(target=generate, args=(source, nb, duree), daemon=True).start()
    return jsonify(ok=True)

def clip(cid):
    if cid not in read(DB, {}): abort(404)
    return OUT / f"{cid}.mp4"

@app.get("/media/<cid>")
def media(cid):
    path = clip(cid)
    return send_from_directory(path.parent.resolve(), path.name,
                               as_attachment="dl" in request.args)

@app.patch("/api/clips/<cid>")
def edit(cid):
    clip(cid)
    new = {k: str(v)[:2200] for k, v in request.json.items() if k in ("titre", "statut", "tags")}
    change(lambda db: db[cid].update(new))
    return jsonify(ok=True)

@app.delete("/api/clips/<cid>")
def delete(cid):
    path = clip(cid)
    path.unlink(missing_ok=True)
    path.with_suffix(".orig.mp4").unlink(missing_ok=True)
    change(lambda db: db.pop(cid))
    return jsonify(ok=True)

@app.post("/api/clips/<cid>/tags")
def auto_tags(cid):
    clip(cid)
    change(lambda db: db[cid].update(tags=hashtags(db[cid]["titre"])))
    return jsonify(ok=True)

@app.post("/api/clips/<cid>/titre")
def burn(cid):
    path = clip(cid)
    orig, tmp, txt = (path.with_suffix(x) for x in (".orig.mp4", ".tmp.mp4", ".txt"))
    if not orig.exists(): shutil.copy(path, orig)
    lines = textwrap.wrap(read(DB, {})[cid]["titre"], 24)[:3]
    if not lines: return jsonify(error="Titre vide"), 400
    filtres = []
    for i, line in enumerate(lines):  # une ligne par filtre pour les centrer
        f = txt.with_suffix(f".{i}.txt"); f.write_text(line)
        filtres.append(f"drawtext=fontfile={FONT}:textfile={f}:expansion=none:fontsize=60:fontcolor=white:"
                       f"box=1:boxcolor=black@0.65:boxborderw=18:x=(w-tw)/2:y={230 + i * 100}")
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(orig), "-vf", ",".join(filtres),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-c:a", "copy", str(tmp)], check=True)
        tmp.replace(path)
    finally:
        for f in OUT.glob(f"{cid}*.txt"): f.unlink()
        tmp.unlink(missing_ok=True)
    change(lambda db: db[cid].update(v=time.time()))
    return jsonify(ok=True)

@app.route("/api/tags", methods=["GET", "POST"])
def base_tags():
    if request.method == "POST": TAGS.write_text(request.json.get("tags", "")[:300])
    return jsonify(tags=TAGS.read_text() if TAGS.exists() else "#fyp #pourtoi #twitchfr #clip")

# ---------- TikTok ----------
@app.get("/api/config")
def get_config():
    key, secret = conf()  # le secret n'est jamais renvoyé au navigateur
    return jsonify(key=key, has_secret=bool(secret), redirect=f"{BASE}/tiktok/callback")

@app.post("/api/config")
def set_config():
    key = request.json.get("key", "").strip()
    secret = request.json.get("secret", "").strip() or conf()[1]
    if not key or not secret:
        return jsonify(error="Il faut les deux clés"), 400
    if key != conf()[0]:
        TOK.unlink(missing_ok=True)
    CONF.write_text(json.dumps({"key": key, "secret": secret})); CONF.chmod(0o600)
    return jsonify(ok=True)

def save_token(data):
    r = requests.post(f"{API}/oauth/token/", timeout=30,
                      data={"client_key": conf()[0], "client_secret": conf()[1], **data}).json()
    if "access_token" not in r:
        abort(502, r.get("error_description", "Connexion TikTok refusée"))
    r["expire_at"] = time.time() + r["expires_in"] - 60
    TOK.write_text(json.dumps(r)); TOK.chmod(0o600)
    return r

def auth():
    t = read(TOK, None)
    if not t: abort(409, "Compte TikTok non connecté")
    if time.time() > t["expire_at"]:
        t = save_token({"grant_type": "refresh_token", "refresh_token": t["refresh_token"]})
    return {"Authorization": f"Bearer {t['access_token']}"}

@app.get("/tiktok/login")
def tt_login():
    if not all(conf()): abort(409, "Ajoute d'abord tes clés TikTok dans le dashboard")
    session["state"] = secrets.token_urlsafe(16)
    return redirect("https://www.tiktok.com/v2/auth/authorize/?" + urlencode({
        "client_key": conf()[0], "response_type": "code", "state": session["state"],
        "scope": "user.info.basic,user.info.stats,video.list,video.upload",
        "redirect_uri": f"{BASE}/tiktok/callback"}))

@app.get("/tiktok/callback")
def tt_callback():
    if request.args.get("state") != session.pop("state", None): abort(403)
    save_token({"grant_type": "authorization_code", "code": request.args.get("code", ""),
                "redirect_uri": f"{BASE}/tiktok/callback"})
    return redirect("/")

@app.get("/api/account")
def account():
    h = auth()
    user = requests.get(f"{API}/user/info/", headers=h, timeout=30, params={
        "fields": "display_name,avatar_url,follower_count,likes_count,video_count"}).json()
    vids = requests.post(f"{API}/video/list/", headers=h, timeout=30, json={"max_count": 12},
        params={"fields": "title,view_count,like_count,share_url"}).json()
    return jsonify(user=user.get("data", {}).get("user", {}),
                   videos=vids.get("data", {}).get("videos", []))

@app.post("/api/clips/<cid>/tiktok")
def send(cid):
    path = clip(cid); size = path.stat().st_size
    chunk = size if size <= 64_000_000 else 10_000_000
    count = size // chunk
    r = requests.post(f"{API}/post/publish/inbox/video/init/", headers=auth(), timeout=30,
        json={"source_info": {"source": "FILE_UPLOAD", "video_size": size,
              "chunk_size": chunk, "total_chunk_count": count}}).json()
    url = r.get("data", {}).get("upload_url")
    if not url: abort(502, r.get("error", {}).get("message", "Envoi refusé"))
    with path.open("rb") as f:
        for i in range(count):
            start = i * chunk
            part = f.read(chunk if i < count - 1 else size - start)
            requests.put(url, data=part, timeout=300, headers={"Content-Type": "video/mp4",
                "Content-Range": f"bytes {start}-{start+len(part)-1}/{size}"}).raise_for_status()
    change(lambda db: db[cid].update(statut="brouillon envoyé"))
    return jsonify(ok=True)
