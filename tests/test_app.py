import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app import browse, filter_engine as fe
from app.lyrics import parse_lyricsfile
from urllib.parse import parse_qs

from app.auth import Auth
from app.config import Settings
from app.main import app
from app.models import Filters, Track
from app.plex_client import PlexClient, parse_lyrics, parse_track
from tests import mock_plex


def T(k="1", **kw):
    return Track(**{"rating_key": k, "title": "t" + k, "artist": "a" + k, **kw})


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    from dataclasses import replace
    from app import main
    s = replace(main.settings, data_dir=str(tmp_path), plex_token="", plex_tv_url="http://plex")
    monkeypatch.setattr(main, "settings", s)
    return s


def login(c, token=mock_plex.TOKEN):
    url = c.post("/api/auth/start", json={}).json()["url"]
    assert c.post("/api/auth/finish", json={}).json() == {"signed_in": False}
    mock_plex.pins[parse_qs(url.split("#?")[1])["code"][0]] = token
    return c.post("/api/auth/finish", json={})


@pytest.fixture
def anon(env):
    mock_plex.state.update(playlists={}, timeline=[], scrobbles=[])
    mock_plex.friend_stats.clear()
    mock_plex.friend_stats["1010"] = {"userRating": 10.0, "viewCount": 7}
    s = Settings(plex_url="http://plex", plex_token=mock_plex.TOKEN, library="Music",
                 data_dir=env.data_dir, plex_tv_url="http://plex", lyrics_online=False)
    tr = httpx.ASGITransport(app=mock_plex.app)
    with TestClient(app) as c:
        app.state.plex = PlexClient(s, transport=tr)
        app.state.plex.tags = browse.TagIndex(app.state.plex)
        app.state.plex.on_load = app.state.plex.tags.start
        app.state.auth = Auth(s, app.state.plex, tr)
        yield c


@pytest.fixture
def client(anon):
    assert login(anon).json() == {"signed_in": True}
    return anon


def test_requires_login(anon):
    for path in ("health", "search?q=a", "suggestions", "now-playing", "track/1000", "stream/1000", "art/300"):
        assert anon.get("/api/" + path).status_code == 401
    assert anon.post("/api/radio/generate", json={}).status_code == 401
    assert anon.post("/api/radio/sync-playlist", json={"rating_keys": ["1000"]}).status_code == 401
    assert anon.post("/api/player/scrobble", json={"rating_key": "1000", "play_id": "x"}).status_code == 401
    assert anon.post("/api/rate", json={"rating_key": "1000", "rating": 10}).status_code == 401
    assert anon.post("/api/prefs", json={}).status_code == 401
    assert login(anon, "stranger-token").status_code == 403
    assert anon.get("/api/health").status_code == 401


def test_users_are_separate(client):
    only_mine = {"filters": {"use_popularity": False}}
    client.post("/api/radio/sync-playlist", json={"rating_keys": ["1000"]})
    client.post("/api/prefs", json={"limit": 25, "recent": ["1000"]})
    owner_cookie = client.cookies.get("cpr_session")
    client.cookies.clear()

    login(client, "friend-token")
    h = client.get("/api/health").json()
    assert h["user"]["name"] == "Sam" and h["prefs"]["limit"] is None
    r = client.post("/api/radio/generate", json=only_mine).json()
    assert r["stats"]["passed_count"] == 1
    assert client.get("/api/now-playing").json() == []
    assert client.post("/api/radio/sync-playlist", json={"rating_keys": ["1010"]}).json()["created"]
    client.post("/api/rate", json={"rating_key": "1590", "rating": 10})
    client.post("/api/player/scrobble", json={"rating_key": "1590", "play_id": "y"})
    assert mock_plex.friend_stats["1590"]["viewCount"] == 1
    assert client.post("/api/radio/generate", json=only_mine).json()["stats"]["passed_count"] == 2
    assert app.state.plex._lib.tracks["1590"].user_rating == 0
    client.post("/api/auth/logout", json={})
    assert client.get("/api/health").status_code == 401

    client.cookies.set("cpr_session", owner_cookie)
    h = client.get("/api/health").json()
    assert h["prefs"]["limit"] == 25 and h["recent"][0]["rating_key"] == "1000"


def test_revoked_token(client):
    client.get("/api/health")
    app.state.auth.clients["100"][0].http.headers["X-Plex-Token"] = "gone"
    assert client.get("/api/track/1000").status_code == 401
    assert client.get("/api/health").status_code == 401


def test_missing_rating_count():
    assert parse_track({"ratingKey": 1, "ratingCount": None}).rating_count == 0


def test_gate():
    f = Filters()
    assert fe.gate(T(rating_count=50000), f) == ["popular"]
    assert fe.gate(T(user_rating=8), f) == ["rated"]
    assert fe.gate(T(view_count=3), f) == ["played"]
    assert fe.gate(T(rating_count=10), f) is None
    assert fe.gate(T(rating_count=90000), Filters(match="all")) is None
    assert fe.gate(T(view_count=5, skip_count=3), Filters(max_skips=3)) is None
    assert fe.gate(T(view_count=5, last_viewed_at=int(time.time())), Filters(exclude_recent_hours=1)) is None


def test_spacing():
    ts = [T(str(i), artist="A" if i < 3 else f"B{i}") for i in range(12)]
    out = [t.artist for t in fe.space_artists(ts, 3, 12)]
    assert all(out[i] not in out[max(0, i - 3):i] for i in range(len(out)))


def test_lyrics():
    assert [l.time_ms for l in parse_lyrics("[ar:x]\n[00:01.50]hi")] == [1500]
    assert parse_lyrics("just words")[0].time_ms is None


def test_api(client):
    assert client.get("/api/health").json()["track_count"] == 600
    assert client.get("/api/search", params={"q": "artist 3"}).json()["artists"]
    assert client.get("/api/now-playing").json()[0]["player"] == "Plexamp"
    r = client.post("/api/radio/generate", json={"seed_rating_key": "1000", "limit": 25}).json()
    assert len(r["tracks"]) == 25 and r["tracks"][0]["rating_key"] == "1000"
    assert not r["stats"]["relaxed_fallback_used"]
    r = client.post("/api/radio/generate", json={"seed_rating_key": "105", "filters": {"min_rating_count": 10**8, "use_rating": False, "use_plays": False}}).json()
    assert r["stats"]["relaxed_fallback_used"] and len(r["tracks"]) > 5
    r = client.post("/api/radio/generate", json={"seed_rating_key": "1599"}).json()
    assert not r["stats"]["sonic_available"] and len(r["tracks"]) > 10
    assert len(client.post("/api/radio/generate", json={"limit": 30}).json()["tracks"]) == 30
    assert client.get("/api/track/1000").json()["lyrics_synced"]
    s = client.get("/api/stream/1000", headers={"Range": "bytes=0-9"})
    assert s.status_code == 206 and len(s.content) == 10
    assert client.get("/api/stream/!!!").status_code == 422
    assert client.get("/api/stream/abc").status_code == 404


def test_playlist_and_scrobble(client):
    assert client.post("/api/radio/sync-playlist", json={"rating_keys": ["1000", "1001"]}).json()["created"]
    assert not client.post("/api/radio/sync-playlist", json={"rating_keys": ["1001", "1002"]}).json()["created"]
    assert list(mock_plex.state["playlists"].values())[0]["items"] == ["1001", "1002"]
    body = {"rating_key": "1000", "play_id": "x", "time_ms": 19000, "duration_ms": 20000}
    client.post("/api/player/scrobble", json={**body, "scrobble": False})
    assert client.post("/api/player/scrobble", json=body).json()["scrobbled"]
    assert not client.post("/api/player/scrobble", json=body).json()["scrobbled"]
    assert mock_plex.state["scrobbles"] == ["1000"]
    assert int(mock_plex.state["timeline"][-1]["time"]) == 16000
    assert client.post("/api/library/refresh").status_code == 403


def test_unanalysed_copy_and_similar_artists(client, monkeypatch):
    from app.plex_client import norm
    assert norm("Blink‐182 Björk's") == "blink 182 bjorks"
    for k, t in mock_plex.tracks.items():
        if k != "1599":
            monkeypatch.setitem(t, "musicAnalysisVersion", "1")
    monkeypatch.setitem(mock_plex.tracks["1599"], "title", "Song 39-0")
    r = client.post("/api/radio/generate", json={"seed_rating_key": "1599"}).json()
    assert r["stats"]["sonic_available"] and r["tracks"][0]["rating_key"] == "1599"
    assert "1585" not in [t["rating_key"] for t in r["tracks"]]

    monkeypatch.setitem(mock_plex.tracks["1599"], "title", "Unique")
    monkeypatch.setitem(mock_plex.artists["139"], "Similar", [{"tag": f"Artist {i}"} for i in range(4)])
    r = client.post("/api/radio/generate", json={"seed_rating_key": "1599"}).json()
    assert "artists similar to" in r["stats"]["fallback_steps"][0]
    assert any("similar" in t["reasons"] for t in r["tracks"])


def test_word_lyrics():
    ln = parse_lyrics("[00:01.00]<00:01.00>Hi <00:01.50>there\n[00:03.00]")[0]
    assert ln.text == "Hi there" and ln.end_ms == 3000 and [w.time_ms for w in ln.words] == [1000, 1500]
    ln = parse_lyricsfile("lines:\n- text: Hi you\n  start_ms: 10\n  end_ms: 90\n  words:\n  - text: 'Hi '\n    start_ms: 10\n")[0]
    assert ln.end_ms == 90 and ln.words[0].text == "Hi "


def test_browse(client):
    h = client.get("/api/home", params={"day": "2026-12-10"}).json()
    assert h["recent"] and h["on_this_day"] and h["added"]
    assert client.get("/api/artists", params={"sort": "name"}).json()["total"] == 40
    s = client.get("/api/songs", params={"sort": "played", "limit": 5}).json()
    assert s["total"] == 600 and s["items"][0]["view_count"] >= s["items"][4]["view_count"]
    assert client.get("/api/songs", params={"q": "album 39"}).json()["total"] == 15
    assert client.get("/api/albums", params={"limit": 5}).json()["items"][0]["track_count"] == 15
    assert client.get("/api/artist/100").json()["albums"][0]["rating_key"] == "300"
    assert [t["index"] for t in client.get("/api/album/300").json()["tracks"]][:2] == [1, 2]
    assert client.get("/api/album/1").status_code == 404
    for kind, name in (("genre", "Pop"), ("mood", "Upbeat"), ("style", "Indie"), ("decade", "1990s")):
        assert client.get(f"/api/category/{kind}", params={"name": name}).json()["tracks"]
    assert client.get("/api/categories").json()["mood"]
    assert client.get("/api/home", params={"day": "2026-06-01"}).json()["on_this_day"] == []
    assert client.get("/api/search", params={"q": "album 3"}).json()["albums"]
    assert client.get("/api/collection/liked").json()


def test_user_playlists(client):
    pid = client.post("/api/playlists", json={"title": "Mine", "rating_keys": ["1000"]}).json()["rating_key"]
    client.post(f"/api/playlist/{pid}/add", json={"rating_keys": ["1001"]})
    items = client.get(f"/api/playlist/{pid}").json()["tracks"]
    client.post(f"/api/playlist/{pid}/remove/{items[0]['item_id']}", json={})
    assert [t["rating_key"] for t in client.get(f"/api/playlist/{pid}").json()["tracks"]] == ["1001"]
    client.cookies.clear()
    login(client, "friend-token")
    assert client.get("/api/playlists").json() == []
    assert client.get(f"/api/playlist/{pid}").status_code == 404
    assert client.post(f"/api/playlist/{pid}/add", json={"rating_keys": ["1001"]}).status_code == 404


def test_extras(client):
    mixes = client.get("/api/mixes").json()
    assert mixes[0]["id"] == "weekly" and len(mixes) > 1
    m = client.get(f"/api/mix/{mixes[1]['id']}").json()
    k = m["tracks"][0]["rating_key"]
    client.post("/api/me/lists", json={"list": "hidden_tracks", "key": k})
    assert k not in [t["rating_key"] for t in client.get(f"/api/mix/{mixes[1]['id']}").json()["tracks"]]
    client.post("/api/me/lists", json={"list": "hidden_artists", "key": "101"})
    r = client.post("/api/radio/generate", json={"limit": 100}).json()
    assert all(t["artist_key"] != "101" for t in r["tracks"])
    client.post("/api/me/lists", json={"list": "saved", "key": "300"})
    assert client.get("/api/me/lists").json()["saved"][0]["rating_key"] == "300"
    s = client.get("/api/stats", params={"period": "all"}).json()
    assert s["plays"] == 200 and s["top_artists"] and s["persona"]["title"]
    assert client.get("/api/audio/1000").json()["gain"] == -9
    client.get("/api/track/1000")
    assert client.get("/api/search", params={"q": "this is lyric"}).json()["lyrics"]
    assert client.get("/api/search", params={"q": "artsit 3"}).json()["corrected"] == "artist 3"

    pid = client.post("/api/playlists", json={"title": "A", "rating_keys": ["1000", "1001", "1002"]}).json()["rating_key"]
    client.post(f"/api/playlist/{pid}/move", json={"item_id": "3"})
    client.post(f"/api/playlist/{pid}/rename", json={"title": "B"})
    p = client.get(f"/api/playlist/{pid}").json()
    assert p["playlist"]["title"] == "B" and p["tracks"][0]["rating_key"] == "1002"
    assert client.get(f"/api/playlist/{pid}/suggest").json()
    client.post(f"/api/playlist/{pid}/delete", json={})
    assert client.get("/api/playlists").json() == []


def test_playback_handoff(client):
    assert client.get("/api/playback").json() == {}
    track = {"rating_key": "1000", "title": "Song", "artist": "Artist"}
    saved = client.post("/api/playback", json={"queue": [track], "idx": 0, "pos": 42, "playing": True, "source": "Album", "id": "pc", "device": "HouseDJ desktop", "repeat": "all"}).json()
    got = client.get("/api/playback").json()
    assert saved["ok"] and got["queue"][0]["rating_key"] == "1000" and got["pos"] == 42 and got["id"] == "pc" and got["device"] == "HouseDJ desktop" and got["repeat"] == "all"
    client.post("/api/playback", json={"queue": [], "idx": 0})
    assert client.get("/api/playback").json()["pos"] == 42
    client.cookies.clear()
    login(client, "friend-token")
    assert client.get("/api/playback").json() == {}


def test_invites_listening_and_pause(client):
    owner = client.cookies.get("cpr_session")
    sid = client.post("/api/shared", json={"title": "Ours", "rating_keys": ["1000"]}).json()["id"]
    token = client.post(f"/api/shared/{sid}/link", json={}).json()["token"]
    client.cookies.clear()
    login(client, "friend-token")
    assert client.post(f"/api/shared/join/{token}", json={}).json()["id"] == sid
    assert client.get(f"/api/shared/{sid}").status_code == 200
    client.post("/api/listening", json={"share": False})
    assert client.get("/api/listening").json()["share"] is False
    client.cookies.clear(); client.cookies.set("cpr_session", owner)

    def until(ws, kind):
        while (m := ws.receive_json())["type"] != kind:
            pass
        return m
    track = {"rating_key": "1000", "title": "Song", "artist": "A"}
    with client.websocket_connect("/api/live?name=PC") as a, client.websocket_connect("/api/live?name=Phone") as b:
        until(a, "hello"); until(b, "hello")
        a.send_json({"type": "state", "state": {"queue": [track], "idx": 0, "playing": True}})
        until(a, "devices")
        b.send_json({"type": "state", "state": {"queue": [track], "idx": 0, "playing": True}})
        assert until(a, "cmd")["cmd"] == "pause"


def test_shared_and_live(client):
    owner = client.cookies.get("cpr_session")
    sid = client.post("/api/shared", json={"title": "Ours", "rating_keys": ["1000"]}).json()["id"]
    client.cookies.clear()
    login(client, "friend-token")
    assert client.get(f"/api/shared/{sid}").status_code == 404
    assert client.get("/api/stats").json()["plays"] == 0
    friend = client.cookies.get("cpr_session")
    client.cookies.clear(); client.cookies.set("cpr_session", owner)
    client.post(f"/api/shared/{sid}/invite", json={"members": ["200"]})
    client.cookies.clear(); client.cookies.set("cpr_session", friend)
    client.post(f"/api/shared/{sid}/add", json={"rating_keys": ["1001"]})
    assert [t["added_by"] for t in client.get(f"/api/shared/{sid}").json()["tracks"]] == ["Alex", "Sam"]

    def until(ws, kind):
        while (m := ws.receive_json())["type"] != kind:
            pass
        return m
    with client.websocket_connect("/api/live?name=A") as a, client.websocket_connect("/api/live?name=B") as b:
        until(a, "hello"); bid = until(b, "hello")["id"]
        a.send_json({"type": "state", "state": {"queue": [{"rating_key": "1000", "title": "x"}], "idx": 0, "pos": 5, "playing": True}})
        a.send_json({"type": "transfer", "to": bid})
        assert until(b, "load")["state"]["pos"] == pytest.approx(5, abs=1)
        a.send_json({"type": "host"})
        rid = until(a, "room")["id"]
        b.send_json({"type": "join", "room": rid})
        assert not until(b, "room")["host"]


def test_remote(client):
    assert client.get("/api/remote/state").status_code == 401
    code = client.post("/api/remote/code", json={}).json()["code"]
    assert client.post("/api/remote/pair", json={"code": "nope"}).status_code == 400
    h = {"Authorization": "Bearer " + client.post("/api/remote/pair", json={"code": code.lower()}).json()["token"]}
    assert client.post("/api/remote/pair", json={"code": code}).status_code == 400
    assert client.get("/api/remote/state", headers=h).json() == {"connected": False}
    with client.websocket_connect("/api/live?name=A") as ws:
        ws.receive_json()
        ws.send_json({"type": "state", "state": {"queue": [{"rating_key": "1000"}], "idx": 0, "playing": True, "volume": 0.5}})
        for _ in range(50):
            st = client.get("/api/remote/state", headers=h).json()
            if st["connected"]:
                break
            time.sleep(0.02)
        assert st["volume"] == 50 and st["track"]["key"] == "1000"
        client.post("/api/remote/cmd", json={"cmd": "volume", "value": 5}, headers=h)
        while (m := ws.receive_json())["type"] != "cmd":
            pass
        assert m["value"] == 5
        client.post("/api/remote/cmd", json={"cmd": "like"}, headers=h)
        assert client.get("/api/remote/state", headers=h).json()["liked"] != st["liked"]
        assert client.get("/api/remote/art", headers=h).status_code == 200
    rid = client.get("/api/remote/links").json()[0]["id"]
    client.cookies.clear()
    assert client.get("/api/playlists", headers=h).status_code == 401
    login(client)
    client.post(f"/api/remote/links/{rid}/delete", json={})
    assert client.get("/api/remote/state", headers=h).status_code == 401


def test_global_playlists(client):
    g = client.post("/api/playlists", json={"title": "1999 ARIA Top 100", "rating_keys": ["1000", "1010"]}).json()["rating_key"]
    mine = client.post("/api/playlists", json={"title": "Mine", "rating_keys": ["1000"]}).json()["rating_key"]
    client.post("/api/rate", json={"rating_key": "1000", "rating": 10})
    assert {p["title"]: p["is_global"] for p in client.get("/api/playlists").json()} == {"1999 ARIA Top 100": True, "Mine": False}
    assert client.post(f"/api/playlist/{mine}/global", json={"on": True}).status_code == 200
    client.cookies.clear()
    login(client, "friend-token")
    assert all(p["readonly"] for p in client.get("/api/playlists").json()) and len(client.get("/api/playlists").json()) == 2
    ts = client.get(f"/api/playlist/{g}").json()["tracks"]
    assert [t["user_rating"] for t in ts] == [0, 10]
    assert client.get(f"/api/art/{g}").status_code == 200
    assert client.post(f"/api/playlist/{g}/delete", json={}).status_code == 404
    assert client.post(f"/api/playlist/{g}/global", json={"on": False}).status_code == 403


def test_cast_stream_allows_the_speaker(client):
    token = client.post("/api/cast/token", json={}).json()["token"]
    popular = client.get("/api/songs", params={"sort": "popular", "limit": 3}).json()["items"]
    assert popular[0]["rating_count"] >= popular[-1]["rating_count"]
    client.cookies.clear()
    info = client.get("/api/cast/info/1000", params={"t": token})
    assert info.status_code == 200 and info.json()["type"].startswith("audio/")
    r = client.get("/api/cast/stream/1000", params={"t": token})
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == "*"
    assert client.get("/api/cast/stream/1000", params={"t": "nope"}).status_code == 401
