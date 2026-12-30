"""A tiny fake Plex server for tests and UI work.

Run:  uvicorn tests.mock_plex:app --port 32499
"""
import contextvars
import io
import math
import random
import struct
import time
import wave

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

app = FastAPI()
TOKEN = "test-token"
rng = random.Random(7)
GENRES = ["Pop", "Rock", "Hip-Hop", "Electronic"]
artists, albums, tracks = {}, {}, {}
state = {"playlists": {}, "timeline": [], "scrobbles": [], "sessions": ["1000"], "next": 9000}
USERS = {TOKEN: {"id": 100, "title": "Alex", "owned": True},
         "friend-token": {"id": 200, "title": "Sam", "owned": False},
         "stranger-token": {"id": 300, "title": "Stranger", "owned": False}}
PERSONAL = ("userRating", "viewCount", "lastViewedAt", "skipCount")
friend_stats: dict[str, dict] = {"1010": {"userRating": 10.0, "viewCount": 7}}
pins: dict[str, str | None] = {}
who = contextvars.ContextVar("who", default=TOKEN)


def view(t: dict) -> dict:
    if who.get() == TOKEN or t.get("type") != "track":
        return t
    return {**{k: v for k, v in t.items() if k not in PERSONAL}, **friend_stats.get(t["ratingKey"], {})}


def stats(k: str) -> dict:
    return tracks[k] if who.get() == TOKEN else friend_stats.setdefault(k, {})

for a in range(40):
    ak, bk = str(100 + a), str(300 + a)
    g = [{"tag": GENRES[a % 4]}]
    artists[ak] = {"ratingKey": ak, "type": "artist", "title": f"Artist {a}", "thumb": f"/t/{ak}", "Genre": g}
    albums[bk] = {"ratingKey": bk, "type": "album", "title": f"Album {a}", "Genre": g, "parentRatingKey": ak,
                  "parentTitle": f"Artist {a}", "year": 1980 + a, "originallyAvailableAt": f"{1980 + a}-12-{a % 28 + 3:02d}",
                  "addedAt": 1700000000 + a, "thumb": f"/t/{bk}", "summary": "A fine record."}
    for n in range(15):
        k = str(1000 + a * 15 + n)
        t = {"ratingKey": k, "type": "track", "title": f"Song {a}-{n}", "grandparentTitle": f"Artist {a}",
             "grandparentRatingKey": ak, "parentTitle": f"Album {a}", "parentRatingKey": bk, "parentYear": 2010,
             "parentThumb": f"/t/{bk}", "index": n + 1, "duration": 20000, "librarySectionID": 1,
             "Media": [{"audioCodec": "pcm", "bitrate": 128, "Part": [{"key": f"/library/parts/{k}/file.wav",
                        "Stream": [{"streamType": 2, "gain": "-9.0"}, {"streamType": 4, "key": f"/library/streams/{k}", "codec": "lrc"}]}]}]}
        if n < 12:
            t["ratingCount"] = int(10 ** rng.uniform(3, 6.5))
        if rng.random() < 0.1:
            t["userRating"] = 8.0
        if rng.random() < 0.2:
            t["viewCount"] = rng.randint(1, 10)
            t["lastViewedAt"] = int(time.time()) - rng.randint(1, 500) * 3600
        if rng.random() < 0.1:
            t["skipCount"] = 6
        tracks[k] = t


def mc(**kw):
    return {"MediaContainer": kw}


def make_wav(sec=20, rate=8000):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(800 * math.sin(i / 3))) for i in range(sec * rate)))
    return b.getvalue()


WAV = make_wav()


@app.middleware("http")
async def auth(request: Request, call_next):
    tok = request.headers.get("x-plex-token")
    public = request.url.path.startswith(("/api/v2/pins", "/auth", "/approve"))
    if not public and tok not in (TOKEN, "friend-token") and not (tok in USERS and request.url.path.startswith("/api/v2")):
        return Response(status_code=401)
    who.set(tok)
    return await call_next(request)


# ---- fake plex.tv ----
@app.post("/api/v2/pins")
def new_pin():
    pid = str(len(pins) + 1)
    pins[pid] = None
    return {"id": pid, "code": pid}


@app.get("/api/v2/pins/{pid}")
def get_pin(pid: str):
    return {"id": pid, "authToken": pins[pid]} if pid in pins else Response(status_code=404)


@app.get("/api/v2/user")
def me():
    return USERS[who.get()]


@app.get("/api/v2/resources")
def resources():
    if who.get() == "stranger-token":
        return []
    return [{"clientIdentifier": "mock", "accessToken": who.get(), "owned": USERS[who.get()]["owned"]}]


@app.get("/auth")
def auth_page():
    return HTMLResponse("""<body style="font:20px sans-serif"><script>
      const q = new URLSearchParams(location.hash.slice(2));
      for (const [t, n] of [['test-token','Alex'],['friend-token','Sam'],['stranger-token','Stranger']]) {
        const a = document.createElement('a'); a.textContent = n; a.style.margin = '20px';
        a.href = '/approve?' + new URLSearchParams({pin: q.get('code'), token: t, back: q.get('forwardUrl')});
        document.body.append(a);
      }</script>""")


@app.get("/approve")
def approve(pin: str, token: str, back: str):
    pins[pin] = token
    return RedirectResponse(back)


@app.get("/")
def root():
    return mc(machineIdentifier="mock")


@app.get("/library/sections")
def sections():
    return mc(Directory=[{"key": "1", "type": "artist", "title": "Music"}])


@app.get("/library/sections/1/all")
def all_items(request: Request, type: int):
    items = [view(t) for t in {8: artists, 9: albums, 10: tracks}[type].values()]
    if "push" in request.query_params:
        items = [t for t in items if any(t.get(f) for f in PERSONAL)]
    if "mood" in request.query_params:
        items = items[:40]
    s = int(request.query_params.get("X-Plex-Container-Start", 0))
    n = int(request.query_params.get("X-Plex-Container-Size", len(items)))
    return mc(Metadata=items[s:s + n], totalSize=len(items))


@app.get("/library/metadata/{keys}")
def meta(keys: str):
    pool = {**tracks, **artists, **albums}
    found = [{**view(pool[k]), "Mood": [{"id": 5, "tag": "Upbeat" if int(k) % 2 else "Mellow"}],
              "Style": [{"id": 6, "tag": "Indie"}]} for k in keys.split(",") if k in pool]
    return mc(Metadata=found) if found else Response(status_code=404)


@app.get("/library/metadata/{key}/allLeaves")
def leaves(key: str):
    return mc(Metadata=[view(t) for t in tracks.values() if key in (t["grandparentRatingKey"], t["parentRatingKey"])])


@app.get("/library/metadata/{key}/nearest")
def nearest(key: str, limit: int = 50, maxDistance: float = 0.25):
    if key == "1599":  # never analysed
        return Response(status_code=404)
    r = random.Random(key)
    out = [{**view(t), "distance": r.random() * 0.8} for t in tracks.values() if t["ratingKey"] != key]
    out = sorted((t for t in out if t["distance"] <= maxDistance), key=lambda t: t["distance"])
    return mc(Metadata=out[:limit])


@app.get("/status/sessions")
def sessions():
    if who.get() != TOKEN:
        return Response(status_code=401)
    return mc(Metadata=[{**tracks[k], "Player": {"title": "Plexamp", "state": "playing"}, "User": {"id": "1", "title": "Alex"}}
                        for k in state["sessions"]])


@app.put("/:/rate")
def rate(key: str, rating: float):
    stats(key)["userRating"] = max(rating, 0)
    return Response()


@app.post("/:/timeline")
def timeline(request: Request):
    state["timeline"].append(dict(request.query_params))
    return mc()


@app.get("/:/scrobble")
def scrobble(key: str):
    state["scrobbles"].append(key)
    stats(key)["viewCount"] = stats(key).get("viewCount", 0) + 1
    return Response()


@app.get("/playlists")
def playlists():
    return mc(Metadata=[{"ratingKey": k, "title": p["title"], "leafCount": len(p["items"]), "composite": f"/t/{k}"} for k, p in state["playlists"].items() if p["owner"] == who.get()])


@app.post("/playlists")
def create(title: str, uri: str):
    state["next"] += 1
    k = str(state["next"])
    state["playlists"][k] = {"title": title, "owner": who.get(), "items": uri.rsplit("/", 1)[1].split(",")}
    return mc(Metadata=[{"ratingKey": k}])


@app.put("/playlists/{k}/items")
def add(k: str, uri: str):
    state["playlists"][k]["items"] += uri.rsplit("/", 1)[1].split(",")
    return mc()


@app.get("/playlists/{k}/items")
def items(k: str):
    return mc(Metadata=[{**view(tracks[t]), "playlistItemID": i + 1} for i, t in enumerate(state["playlists"][k]["items"])])


@app.delete("/playlists/{k}/items/{i}")
def remove(k: str, i: int):
    state["playlists"][k]["items"].pop(i - 1)
    return Response()


@app.put("/playlists/{k}/items/{i}/move")
def move(k: str, i: int, after: int = 0):
    it = state["playlists"][k]["items"]
    x = it[i - 1]
    anchor = it[after - 1] if after else None
    it.remove(x)
    it.insert(it.index(anchor) + 1 if anchor else 0, x)
    return mc()


@app.put("/playlists/{k}")
def rename(k: str, title: str):
    state["playlists"][k]["title"] = title
    return Response()


@app.delete("/playlists/{k}")
def drop(k: str):
    del state["playlists"][k]
    return Response()


@app.get("/status/sessions/history/all")
def history(accountID: str):
    r = random.Random(3)
    now = int(time.time())
    return mc(Metadata=[{"ratingKey": str(1000 + r.randint(0, 80)), "viewedAt": now - (200 - i) * 9000, "accountID": 1}
                        for i in range(200)] if accountID == "1" else [])


@app.delete("/playlists/{k}/items")
def clear(k: str):
    state["playlists"][k]["items"] = []
    return Response()


@app.get("/library/parts/{k}/file.wav")
def part(k: str, request: Request):
    rng_h = request.headers.get("range")
    if rng_h:
        a, _, b = rng_h.removeprefix("bytes=").partition("-")
        a, b = int(a), int(b) if b else len(WAV) - 1
        return Response(WAV[a:b + 1], 206, {"Content-Range": f"bytes {a}-{b}/{len(WAV)}", "Accept-Ranges": "bytes"}, "audio/wav")
    return Response(WAV, media_type="audio/wav", headers={"Accept-Ranges": "bytes"})


@app.get("/library/streams/{k}")
def lyrics(k: str):
    return Response("\n".join(f"[00:{i * 2:02d}.00]This is lyric line {i + 1}" for i in range(10)))


@app.get("/photo/:/transcode")
def photo(url: str):
    h = int(url.rsplit("/", 1)[1]) * 47 % 360
    return Response(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="10" height="10" fill="hsl({h},60%,45%)"/><circle cx="5" cy="5" r="3" fill="hsl({h + 40},70%,65%)"/></svg>', media_type="image/svg+xml")
