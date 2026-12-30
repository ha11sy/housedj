"""Environment configuration and default filter settings."""
import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    plex_url: str = os.getenv("PLEX_URL", "http://localhost:32400").rstrip("/")
    plex_token: str = os.getenv("PLEX_TOKEN", "").strip()
    library: str = os.getenv("PLEX_MUSIC_LIBRARY", "Music").strip()
    port: int = int(os.getenv("PORT") or 8088)
    playlist_name: str = os.getenv("PLAYLIST_NAME") or "Hits Radio - Live"
    cache_seconds: int = int(float(os.getenv("LIBRARY_CACHE_MINUTES") or 15) * 60)
    data_dir: str = os.getenv("DATA_DIR") or "data"
    plex_tv_url: str = (os.getenv("PLEX_TV_URL") or "https://plex.tv").rstrip("/")
    plex_auth_url: str = os.getenv("PLEX_AUTH_URL") or "https://app.plex.tv/auth"
    lyrics_online: bool = (os.getenv("LYRICS_ONLINE") or "true").lower() in ("1", "true", "yes", "on")
    lyrics_index: int = int(os.getenv("LYRICS_INDEX_LIMIT") or 3000)
    global_playlists: str = os.getenv("GLOBAL_PLAYLISTS") or r"\bARIA\b"
    session_days: int = int(os.getenv("SESSION_DAYS") or 30)
    jellyfin_url: str = (os.getenv("JELLYFIN_URL") or "").rstrip("/")
    jellyfin_token: str = os.getenv("JELLYFIN_TOKEN", "").strip()
    jellyfin_user_id: str = os.getenv("JELLYFIN_USER_ID", "").strip()
    jellyfin_library: str = os.getenv("JELLYFIN_MUSIC_LIBRARY", "Music").strip()


settings = Settings()

CLIENT_ID = "plex-hits-radio"

# Radio defaults
DEFAULT_MAX_DISTANCE = 0.35
DEFAULT_QUEUE_LENGTH = 50
MIN_CANDIDATES = 150
MAX_CANDIDATES = 250
MIN_SURVIVORS = 10          # below this the fallback chain starts
RELAXED_DISTANCE = 0.50
RELAX_STEPS = (0.5, 0.25, 0.1)
REFILL_THRESHOLD = 3

# Scrobble once past half the track or four minutes, whichever comes first.
SCROBBLE_FRACTION = 0.5
SCROBBLE_MAX_MS = 4 * 60 * 1000
