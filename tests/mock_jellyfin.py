"""A tiny fake Jellyfin server for tests."""
from fastapi import FastAPI, Request, Response

app = FastAPI()
USER = "user-1"
TOKEN = "jf-token"
TRACK = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
ALBUM = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
ARTIST = "cccccccccccccccccccccccccccccccc"
LIB = "dddddddddddddddddddddddddddddddd"
state = {"fav": set(), "plays": {}, "lists": {}}
WAV = b"RIFF" + b"\x00" * 64


def item(**kw):
    return {"ImageTags": {"Primary": "1"}, "UserData": {"PlayCount": state["plays"].get(kw["Id"], 0),
            "IsFavorite": kw["Id"] in state["fav"]}, "Genres": ["Pop"], **kw}


@app.post("/Users/AuthenticateByName")
async def login(request: Request):
    body = await request.json()
    if body.get("Username") != "alex" or body.get("Pw") != "secret":
        return Response(status_code=401)
    return {"AccessToken": TOKEN, "User": {"Id": USER, "Name": "Alex", "Policy": {"IsAdministrator": True}}}


@app.get("/Users/{uid}/Views")
def views(uid: str):
    return {"Items": [{"Id": LIB, "Name": "Music", "CollectionType": "music"}]}


@app.get("/Users/{uid}/Items")
def items(uid: str, IncludeItemTypes: str = "", ParentId: str = ""):
    if IncludeItemTypes == "Playlist":
        return {"Items": [{"Id": k, "Name": p["title"], "MediaType": "Audio", "ChildCount": len(p["ids"])} for k, p in state["lists"].items()], "TotalRecordCount": len(state["lists"])}
    if IncludeItemTypes == "Audio":
        rows = [item(Id=TRACK, Name="Test Song", Type="Audio", Album="Test Album", AlbumId=ALBUM, AlbumArtist="Test Artist",
                     Artists=["Test Artist"], ArtistItems=[{"Id": ARTIST, "Name": "Test Artist"}], ProductionYear=2020,
                     RunTimeTicks=180 * 10_000_000, IndexNumber=1, ParentIndexNumber=1, CommunityRating=8,
                     MediaSources=[{"Container": "mp3", "Bitrate": 320000}])]
    elif IncludeItemTypes == "MusicAlbum":
        rows = [item(Id=ALBUM, Name="Test Album", Type="MusicAlbum", AlbumArtist="Test Artist",
                     ArtistItems=[{"Id": ARTIST, "Name": "Test Artist"}], ProductionYear=2020, PremiereDate="2020-01-02")]
    else:
        rows = [item(Id=ARTIST, Name="Test Artist", Type="MusicArtist")]
    return {"Items": rows, "TotalRecordCount": len(rows)}


@app.get("/Users/{uid}/Items/{iid}")
def one(uid: str, iid: str):
    return item(Id=iid, Name="Test Song", Type="Audio", Overview="A song", Genres=["Pop"])


@app.get("/Items/{iid}/InstantMix")
def mix(iid: str):
    return {"Items": [{"Id": TRACK}]}


@app.get("/Audio/{iid}/Lyrics")
def lyrics(iid: str):
    return {"Lyrics": [{"Text": "Hello from Jellyfin"}]}


@app.get("/Audio/{iid}/stream")
def stream(iid: str):
    return Response(WAV, media_type="audio/mpeg")


@app.get("/Items/{iid}/Images/Primary")
def art(iid: str):
    return Response(b"img", media_type="image/jpeg")


@app.post("/Users/{uid}/FavoriteItems/{iid}")
def fav(uid: str, iid: str):
    state["fav"].add(iid)
    return {"ok": True}


@app.delete("/Users/{uid}/FavoriteItems/{iid}")
def unfav(uid: str, iid: str):
    state["fav"].discard(iid)
    return Response()


@app.post("/Users/{uid}/PlayedItems/{iid}")
def played(uid: str, iid: str):
    state["plays"][iid] = state["plays"].get(iid, 0) + 1
    return {"ok": True}


@app.post("/Sessions/Playing")
@app.post("/Sessions/Playing/Progress")
@app.post("/Sessions/Playing/Stopped")
def playing():
    return Response()


@app.get("/Sessions")
def sessions():
    return []


@app.post("/Playlists")
async def create(request: Request):
    body = await request.json()
    pid = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
    state["lists"][pid] = {"title": body.get("Name") or "List", "ids": body.get("Ids") or []}
    return {"Id": pid}


@app.get("/Playlists/{pid}/Items")
def list_items(pid: str):
    ids = state["lists"].get(pid, {}).get("ids") or []
    return {"Items": [{"Id": i, "PlaylistItemId": i} for i in ids]}


@app.post("/Playlists/{pid}/Items")
def add(pid: str, Ids: str = ""):
    state["lists"][pid]["ids"] += [x for x in Ids.split(",") if x]
    return Response()


@app.delete("/Playlists/{pid}/Items")
def remove(pid: str, EntryIds: str = ""):
    state["lists"][pid]["ids"] = [x for x in state["lists"][pid]["ids"] if x != EntryIds]
    return Response()


@app.delete("/Items/{pid}")
def drop(pid: str):
    state["lists"].pop(pid, None)
    return Response()
