"""Request and response schemas."""
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from . import config

RatingKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9:_-]{1,80}$")]


class Track(BaseModel):
    rating_key: str
    title: str
    artist: str
    album_artist: str = ""
    artist_key: str = ""
    album: str = ""
    album_key: str = ""
    year: int | None = None
    duration: int = 0  # milliseconds
    has_art: bool = False
    rating_count: int = 0
    user_rating: float = 0.0
    view_count: int = 0
    skip_count: int = 0
    last_viewed_at: int | None = None
    distance: float | None = None
    index: int = 0
    disc: int = 1
    item_id: str | None = None  # playlist entry id
    analyzed: bool = True  # False when Plex has no sonic analysis for it
    reasons: list[str] = []


class Artist(BaseModel):
    rating_key: str
    title: str
    has_art: bool = False
    track_count: int = 0
    album_count: int = 0
    popularity: int = 0
    genres: list[str] = []


class Album(BaseModel):
    rating_key: str
    title: str
    artist: str = ""
    artist_key: str = ""
    year: int | None = None
    released: str | None = None  # YYYY-MM-DD
    added_at: int = 0
    has_art: bool = False
    track_count: int = 0
    popularity: int = 0
    genres: list[str] = []
    kind: str = "Album"


class Playlist(BaseModel):
    rating_key: str
    title: str
    track_count: int = 0
    duration: int = 0
    smart: bool = False
    has_art: bool = False
    updated_at: int = 0
    is_global: bool = False
    readonly: bool = False
    can_publish: bool = False


class Filters(BaseModel):
    match: Literal["any", "all"] = "any"
    use_popularity: bool = True
    min_rating_count: int = Field(50000, ge=0, le=100_000_000)
    use_rating: bool = True
    min_stars: float = Field(4.0, ge=0.5, le=5.0)
    use_plays: bool = True
    min_plays: int = Field(3, ge=1, le=10000)
    max_skips: int | None = Field(None, ge=1, le=10000)
    exclude_recent_hours: float | None = Field(None, gt=0, le=24 * 365)
    artist_spacing: int = Field(3, ge=0, le=10)
    favor_personal: bool = True  # put tracks you rated or play more often up front


class GenerateRequest(BaseModel):
    seed_rating_key: RatingKey | None = None  # None means library hits shuffle
    max_distance: float = Field(config.DEFAULT_MAX_DISTANCE, ge=0.05, le=1.0)
    limit: int = Field(config.DEFAULT_QUEUE_LENGTH, ge=1, le=200)
    candidates: int | None = Field(None, ge=50, le=500)
    filters: Filters = Filters()
    include_seed: bool = True
    exclude_keys: list[RatingKey] = Field(default_factory=list, max_length=5000)
    recent_artists: list[str] = Field(default_factory=list, max_length=20)
    preview: bool = False  # only compute stats, skip fallbacks


class FilterStats(BaseModel):
    total_sonic_candidates: int = 0
    passed_count: int = 0
    relaxed_fallback_used: bool = False
    fallback_steps: list[str] = []
    sonic_available: bool = True
    effective_max_distance: float | None = None
    returned_count: int = 0


class GenerateResponse(BaseModel):
    mode: Literal["radio", "shuffle"]
    title: str
    seed: Track | None = None
    tracks: list[Track]
    stats: FilterStats


class SearchResponse(BaseModel):
    tracks: list[Track]
    artists: list[Artist]
    albums: list[Album] = []
    corrected: str | None = None
    lyrics: list[dict] = []


class NowPlaying(BaseModel):
    track: Track
    player: str = ""
    user: str = ""
    state: str = ""


class PlaylistRequest(BaseModel):
    rating_keys: list[RatingKey] = Field(min_length=1, max_length=1000)


class PlaylistResponse(BaseModel):
    name: str
    rating_key: str
    count: int
    created: bool


class PlaybackRequest(BaseModel):
    rating_key: RatingKey
    play_id: str = Field(min_length=1, max_length=64)
    state: Literal["playing", "paused", "stopped", "buffering"] = "playing"
    time_ms: int = Field(0, ge=0)
    duration_ms: int = Field(0, ge=0)
    scrobble: bool = True


class LyricWord(BaseModel):
    time_ms: int
    text: str


class LyricLine(BaseModel):
    time_ms: int | None = None
    end_ms: int | None = None
    text: str
    words: list[LyricWord] = []


class Lyrics(BaseModel):
    lines: list[LyricLine] = []
    synced: bool = False
    word_synced: bool = False
    source: str = ""
    credit: str = ""


class TrackDetails(BaseModel):
    track: Track
    genres: list[str] = []
    moods: list[str] = []
    codec: str = ""
    bitrate: int | None = None
    lyrics: list[LyricLine] = []
    lyrics_synced: bool = False
    lyrics_word_synced: bool = False
    lyrics_source: str = ""
    lyrics_credit: str = ""


class RatingRequest(BaseModel):
    rating_key: RatingKey
    rating: float = Field(ge=0, le=10)  # 0 clears the rating


class Prefs(BaseModel):
    filters: Filters | None = None
    max_distance: float | None = Field(None, ge=0.05, le=1.0)
    limit: int | None = Field(None, ge=1, le=200)
    endless: bool | None = None
    recent: list[RatingKey] = Field(default_factory=list, max_length=8)


class NewPlaylist(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    rating_keys: list[RatingKey] = Field(min_length=1, max_length=1000)
