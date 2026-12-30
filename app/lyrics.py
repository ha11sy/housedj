"""Lyrics parsing and optional lookup from LRCLIB."""
import json
import logging
import re
import xml.etree.ElementTree as ET
from collections import OrderedDict

import httpx
import yaml

from .models import LyricLine, Lyrics, LyricWord, Track

log = logging.getLogger("hits-radio")
LRC = re.compile(r"\[(\d+):(\d+(?:[.:]\d+)?)\]")
WORD = re.compile(r"<(\d+):(\d+(?:[.:]\d+)?)>")
_Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _int(v, default=None):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _ms(mm: str, ss: str) -> int:
    return int((int(mm) * 60 + float(ss.replace(":", "."))) * 1000)


def _line(start, end, spans: list[tuple]) -> LyricLine:
    text = "".join(s for s, _ in spans).strip()
    words = []
    if len(spans) > 1 and all(t is not None for _, t in spans) and len({t for _, t in spans}) > 1:
        words = [LyricWord(time_ms=t, text=s) for s, t in spans]
    return LyricLine(time_ms=start, end_ms=end, text=text, words=words)


def _lrc_words(raw: str) -> list[LyricWord]:
    parts = WORD.split(raw)
    if len(parts) < 4:
        return []
    return [LyricWord(time_ms=_ms(parts[i], parts[i + 1]), text=parts[i + 2])
            for i in range(1, len(parts) - 2, 3) if parts[i + 2]]


def parse_lyrics(body: str) -> list[LyricLine]:
    """Accept Plex JSON/XML lyrics, LRC (including word-timed) or plain text."""
    body = body.strip().lstrip("﻿")
    lines: list[LyricLine] = []
    if body.startswith("{"):
        try:
            for block in json.loads(body).get("MediaContainer", {}).get("Lyrics", []):
                for ln in block.get("Line", []):
                    lines.append(_line(_int(ln.get("startOffset")), _int(ln.get("endOffset")),
                                       [(s.get("text", ""), _int(s.get("startOffset"))) for s in ln.get("Span", [])]))
        except (ValueError, AttributeError):
            return []
    elif body.startswith("<") and not WORD.match(body):
        try:
            for ln in ET.fromstring(body).iter("Line"):
                lines.append(_line(_int(ln.get("startOffset")), _int(ln.get("endOffset")),
                                   [(s.get("text", ""), _int(s.get("startOffset"))) for s in ln.iter("Span")]))
        except ET.ParseError:
            return []
    else:
        for raw in body.splitlines():
            stamps = LRC.findall(raw)
            if stamps:
                rest = LRC.sub("", raw).strip()
                text = WORD.sub("", rest).strip()
                for mm, ss in stamps:
                    lines.append(LyricLine(time_ms=_ms(mm, ss), text=text,
                                           words=_lrc_words(rest) if len(stamps) == 1 else []))
            elif not re.match(r"^\[[a-zA-Z]+:.*\]$", raw.strip()):
                lines.append(LyricLine(text=raw.strip()))
        if any(ln.time_ms is not None for ln in lines):
            lines = sorted((ln for ln in lines if ln.time_ms is not None), key=lambda ln: ln.time_ms)
            # An empty timed line marks where the previous one ends.
            for a, b in zip(lines, lines[1:]):
                if a.text and not b.text:
                    a.end_ms = b.time_ms
    return [ln for ln in lines if ln.text]


def parse_lyricsfile(body: str) -> list[LyricLine]:
    try:
        data = yaml.load(body, Loader=_Loader) or {}
        out = []
        for ln in data.get("lines") or []:
            text = str(ln.get("text") or "").strip()
            start = _int(ln.get("start_ms"))
            if not text or start is None:
                continue
            words = [LyricWord(time_ms=_int(w.get("start_ms"), start), text=str(w.get("text", "")))
                     for w in ln.get("words") or []]
            out.append(LyricLine(time_ms=start, end_ms=_int(ln.get("end_ms")), text=text, words=words))
        return out
    except (yaml.YAMLError, AttributeError, TypeError):
        return []


def plex_credit(body: str) -> str:
    if not body.lstrip().startswith("{"):
        return ""
    try:
        block = json.loads(body)["MediaContainer"]["Lyrics"][0]
        return " · ".join(x for x in (block.get("author"), block.get("by")) if x)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return ""


def bundle(lines: list[LyricLine], source: str, credit: str = "") -> Lyrics:
    synced = any(ln.time_ms for ln in lines)
    return Lyrics(lines=lines, synced=synced, word_synced=synced and any(ln.words for ln in lines),
                  source=source if lines else "", credit=credit)


def rank(l: Lyrics) -> int:
    return 3 if l.word_synced else 2 if l.synced else 1 if l.lines else 0


_FEAT = re.compile(r"\s+(feat\.?|ft\.?|featuring|with)\s+.*$", re.I)
_EXTRA = re.compile(r"\s*[\(\[].*?[\)\]]|\s+-\s+.*(remaster|version|edit|mono|stereo).*$", re.I)


class OnlineLyrics:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self.http = httpx.AsyncClient(base_url="https://lrclib.net", transport=transport, timeout=6,
                                      headers={"User-Agent": "HouseDJ/1.1"})
        self.cache: OrderedDict[str, Lyrics] = OrderedDict()

    async def close(self):
        await self.http.aclose()

    async def _search(self, title: str, artist: str) -> list[dict]:
        r = await self.http.get("/api/search", params={"track_name": title, "artist_name": artist})
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    async def find(self, t: Track) -> Lyrics:
        if t.rating_key in self.cache:
            return self.cache[t.rating_key]
        artist, title = _FEAT.sub("", t.artist), _EXTRA.sub("", t.title).strip() or t.title
        try:
            found = await self._search(title, artist)
        except (httpx.HTTPError, ValueError) as e:
            log.info("Online lyrics lookup failed: %s", type(e).__name__)
            return Lyrics()
        secs = t.duration / 1000
        best = Lyrics()
        close = [d for d in found if not secs or abs((d.get("duration") or 0) - secs) <= 4]
        close.sort(key=lambda d: (not d.get("hasWordSync"), not d.get("syncedLyrics"),
                                  abs((d.get("duration") or 0) - secs)))
        for d in close[:3]:
            lines = parse_lyricsfile(d["lyricsfile"]) if d.get("hasWordSync") and d.get("lyricsfile") else []
            lines = lines or parse_lyrics(d.get("syncedLyrics") or d.get("plainLyrics") or "")
            cand = bundle(lines, "LRCLIB")
            if rank(cand) > rank(best):
                best = cand
            if best.word_synced:
                break
        if not best.lines:
            # Timing from a different cut would drift, so keep only the words.
            for d in found[:5]:
                if d.get("plainLyrics"):
                    best = bundle(parse_lyrics(d["plainLyrics"]), "LRCLIB")
                    break
        self.cache[t.rating_key] = best
        while len(self.cache) > 300:
            self.cache.popitem(last=False)
        return best
