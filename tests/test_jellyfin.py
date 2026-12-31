import httpx
from fastapi.testclient import TestClient

from app.auth import Auth
from app.config import Settings
from app.jellyfin_client import JellyfinClient
from app.main import app
from tests import mock_jellyfin


def jelly_settings(tmp):
    return Settings(plex_token="", jellyfin_url="http://jelly", jellyfin_token=mock_jellyfin.TOKEN,
                    jellyfin_user_id=mock_jellyfin.USER, jellyfin_library="Music", data_dir=str(tmp), lyrics_online=False)


def test_jellyfin_sign_in_library_and_playback(tmp_path):
    mock_jellyfin.state.update(fav=set(), plays={}, lists={})
    s = jelly_settings(tmp_path)
    tr = httpx.ASGITransport(app=mock_jellyfin.app)
    with TestClient(app) as c:
        app.state.plex = JellyfinClient(s, transport=tr)
        app.state.auth = Auth(s, app.state.plex, tr)
        app.state.plex.store = app.state.auth.store
        assert c.get("/api/setup").json()["jellyfin"] is True
        bad = c.post("/api/auth/jellyfin", json={"username": "alex", "password": "nope"})
        assert bad.status_code == 403
        ok = c.post("/api/auth/jellyfin", json={"username": "alex", "password": "secret"})
        assert ok.json() == {"signed_in": True}
        health = c.get("/api/health").json()
        assert health["ok"] and health["track_count"] == 1
        assert health["library"] == "Music"
        search = c.get("/api/search", params={"q": "Test"}).json()
        assert search["tracks"][0]["title"] == "Test Song"
        key = search["tracks"][0]["rating_key"]
        assert c.get(f"/api/stream/{key}").status_code == 200
        assert c.post("/api/rate", json={"rating_key": key, "rating": 10}).json()["ok"]
        created = c.post("/api/playlists", json={"title": "Road", "rating_keys": [key]}).json()
        listed = c.get(f"/api/playlist/{created['rating_key']}").json()
        assert listed["tracks"][0]["rating_key"] == key
        radio = c.post("/api/radio/generate", json={"seed_rating_key": key, "limit": 5}).json()
        assert radio["mode"] == "radio"


def test_setup_accepts_only_plex_or_jellyfin(tmp_path, monkeypatch):
    from dataclasses import replace
    from app import main
    s = replace(main.settings, data_dir=str(tmp_path), plex_token="", jellyfin_token="", jellyfin_url="")
    monkeypatch.setattr(main, "settings", s)
    with TestClient(app) as c:
        both = c.post("/api/setup", json={"mode": "both", "plex_url": "http://plex", "plex_token": "token",
                                          "jellyfin_url": "http://jelly", "jellyfin_user": "alex", "jellyfin_password": "secret"})
        assert both.status_code == 400
        assert both.json()["detail"] == "Choose Plex or Jellyfin."
