package app.housedj;

import android.os.Bundle;
import androidx.media3.common.*;
import java.io.IOException;
import java.net.URLEncoder;
import java.time.LocalDate;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import org.json.*;

/** The browse tree Android Auto shows. */
final class Catalog {
    static final class Load {
        List<JSONObject> tracks = new ArrayList<>(); String title = "", ctx = ""; JSONObject radio; boolean autoplay, resume; int index;
    }
    static final Map<String, Load> cache = new ConcurrentHashMap<>();
    static final Map<String, MediaItem> seen = new ConcurrentHashMap<>();

    static MediaItem track(JSONObject t, String id) {
        MediaMetadata.Builder m = new MediaMetadata.Builder().setTitle(t.optString("title")).setArtist(t.optString("artist"))
                .setAlbumTitle(t.optString("album")).setIsBrowsable(false).setIsPlayable(true).setMediaType(MediaMetadata.MEDIA_TYPE_MUSIC);
        if (t.optBoolean("has_art")) m.setArtworkUri(Api.art(Api.artKey(t)));
        return new MediaItem.Builder().setMediaId(id).setMediaMetadata(m.build()).build();
    }
    static MediaItem node(String id, String title, String sub, String art, boolean playable, String group) {
        MediaMetadata.Builder m = new MediaMetadata.Builder().setTitle(title).setSubtitle(sub).setArtist(sub)
                .setIsBrowsable(!playable).setIsPlayable(playable).setMediaType(MediaMetadata.MEDIA_TYPE_PLAYLIST);
        if (art != null && !art.isEmpty()) m.setArtworkUri(Api.art(art));
        if (group != null) { Bundle b = new Bundle(); b.putString("android.media.browse.CONTENT_STYLE_GROUP_TITLE_HINT", group); m.setExtras(b); }
        MediaItem i = new MediaItem.Builder().setMediaId(id).setMediaMetadata(m.build()).build();
        seen.put(id, i); return i;
    }
    static MediaItem folder(String id, String title, String sub, String art, String group) { return node(id, title, sub, art, false, group); }
    static String art(JSONObject o) { return o.optBoolean("has_art") ? o.optString("rating_key") : null; }

    static JSONObject radioRequest(String seed) {
        JSONObject r = Api.obj(Api.prefs().getString("radio", "{}"));
        return Api.put(r, "seed_rating_key", seed);
    }
    static void learnPrefs() throws IOException {
        JSONObject hl = Api.get("/health"), p = hl.optJSONObject("prefs"), d = hl.optJSONObject("defaults");
        JSONObject r = new JSONObject();
        Api.put(r, "filters", p.optJSONObject("filters") != null ? p.optJSONObject("filters") : d.optJSONObject("filters"));
        Api.put(r, "max_distance", p.isNull("max_distance") ? d.optDouble("max_distance") : p.optDouble("max_distance"));
        Api.put(r, "limit", p.isNull("limit") ? d.optInt("limit") : p.optInt("limit"));
        Api.prefs().edit().putString("radio", r.toString()).apply();
    }

    static List<JSONObject> list(JSONArray a) { List<JSONObject> l = new ArrayList<>(); if (a != null) for (int i = 0; i < a.length(); i++) l.add(a.optJSONObject(i)); return l; }
    static String enc(String s) { try { return URLEncoder.encode(s, "UTF-8"); } catch (Exception e) { return s; } }

    static List<MediaItem> children(String id) throws IOException {
        List<MediaItem> out = new ArrayList<>();
        if (id.equals("root")) {
            if (!Api.cookie().isEmpty()) {
                out.add(folder("home", "Home", "", null, null));
                out.add(folder("playlists", "Playlists", "", null, null));
                out.add(folder("library", "Library", "", null, null));
            }
            out.add(folder("downloads", "Downloads", "", null, null));
            return out;
        }
        if (id.equals("downloads")) {
            synchronized (Store.class) {
                JSONArray g = Store.groups();
                for (int i = 0; i < g.length(); i++) {
                    JSONObject o = g.optJSONObject(i); List<JSONObject> ts = Store.tracks(o.optString("id"));
                    if (!ts.isEmpty()) out.add(folder("dl:" + o.optString("id"), o.optString("title"), ts.size() + " songs", Api.artKey(ts.get(0)), null));
                }
            }
            return out;
        }
        try {
            switch (id) {
                case "home": {
                    out.add(node("hits", "Library Hits Shuffle", "Everyone-knows-this mix", null, true, null));
                    out.add(folder("list:liked", "Liked Songs", "Your favourites", null, null));
                    try {
                        int n = 0;
                        for (JSONObject t : list(Api.list("/collection/recent"))) {
                            if (n++ == 12) break;
                            MediaItem item = track(t, "recent|" + t.optString("rating_key"));
                            Bundle b = new Bundle(); b.putString("android.media.browse.CONTENT_STYLE_GROUP_TITLE_HINT", "Recently played");
                            out.add(item.buildUpon().setMediaMetadata(item.mediaMetadata.buildUpon().setExtras(b).build()).build());
                        }
                    } catch (IOException ignored) {}
                    try { for (JSONObject m : list(Api.list("/mixes?day=" + LocalDate.now()))) out.add(folder("mix:" + m.optString("id"), m.optString("title"), m.optString("subtitle"), m.optJSONArray("covers").optString(0), "Made for you")); }
                    catch (IOException ignored) {}
                    for (JSONObject a : list(Api.get("/home?day=" + LocalDate.now()).optJSONArray("recent"))) out.add(folder("album:" + a.optString("rating_key"), a.optString("title"), a.optString("artist"), art(a), "Jump back in"));
                    return out;
                }
                case "playlists":
                    for (JSONObject p : list(Api.list("/shared"))) out.add(folder("shared:" + p.optString("id"), p.optString("title"), "Shared playlist", null, "Shared"));
                    for (JSONObject p : list(Api.list("/playlists"))) out.add(folder("playlist:" + p.optString("rating_key"), p.optString("title"), p.optInt("track_count") + " songs", art(p), p.optBoolean("is_global") ? "Global playlists" : "My playlists"));
                    return out;
                case "library":
                    out.add(folder("list:liked", "Liked Songs", "", null, null));
                    out.add(folder("list:recent", "Recently Played", "", null, null));
                    out.add(folder("list:top", "Most Played", "", null, null));
                    JSONObject l = Api.get("/me/lists");
                    for (JSONObject a : list(l.optJSONArray("followed"))) out.add(folder("artist:" + a.optString("rating_key"), a.optString("title"), "Artist", art(a), "Followed artists"));
                    for (JSONObject a : list(l.optJSONArray("saved"))) out.add(folder("album:" + a.optString("rating_key"), a.optString("title"), a.optString("artist"), art(a), "Saved albums"));
                    return out;
            }
        } catch (IOException e) {
            if (Store.all(true).isEmpty()) throw e;
            return children("downloads");
        }
        Load ld = id.startsWith("search:") && cache.containsKey(id) ? cache.get(id) : load(id);
        if (!ld.tracks.isEmpty()) out.add(node("shuffle|" + id, "Shuffle play", ld.title, null, true, null));
        for (int i = 0; i < Math.min(200, ld.tracks.size()); i++) out.add(track(ld.tracks.get(i), i + "|" + id));
        return out;
    }

    static String title(String id, String d) { MediaItem m = seen.get(id); return m != null ? String.valueOf(m.mediaMetadata.title) : d; }

    static Load load(String id) throws IOException {
        Load l = new Load();
        int c = id.indexOf(':'); String kind = c < 0 ? id : id.substring(0, c), k = c < 0 ? "" : id.substring(c + 1);
        l.title = title(id, "Queue"); l.ctx = "#/" + kind + "/" + k;
        switch (kind) {
            case "dl": l.tracks = Store.tracks(k); synchronized (Store.class) { JSONObject g = Store.find(k); l.title = g != null ? g.optString("title") : "Downloads"; } l.ctx = "#/downloads/" + k; break;
            case "list": l.tracks = list(Api.list("/collection/" + k)); break;
            case "mix": { JSONObject r = Api.get("/mix/" + k + "?day=" + LocalDate.now()); l.tracks = list(r.optJSONArray("tracks")); l.title = r.optString("title"); } break;
            case "album": case "artist": case "playlist": case "shared": { JSONObject r = Api.get("/" + kind + "/" + k); l.tracks = list(r.optJSONArray("tracks")); JSONObject o = r.optJSONObject(kind.equals("shared") ? "playlist" : kind); if (o != null) l.title = o.optString("title"); } break;
            case "hits": case "radio": {
                try { learnPrefs(); } catch (IOException ignored) {}
                JSONObject r = Api.post("/radio/generate", radioRequest(k.isEmpty() ? null : k));
                l.tracks = list(r.optJSONArray("tracks")); r.remove("tracks"); l.radio = r; l.autoplay = true; l.ctx = "";
                l.title = "radio".equals(r.optString("mode")) ? r.optString("title") : "Everyone Knows This";
                break;
            }
            case "search":
                l.title = "Search: " + k; l.ctx = "";
                try {
                    JSONObject r = Api.get("/search?limit=30&q=" + enc(k));
                    List<JSONObject> ar = list(r.optJSONArray("artists"));
                    if (!ar.isEmpty() && ar.get(0).optString("title").equalsIgnoreCase(k.trim())) { l.tracks = list(Api.get("/artist/" + ar.get(0).optString("rating_key")).optJSONArray("tracks")); l.title = ar.get(0).optString("title"); }
                    else l.tracks = list(r.optJSONArray("tracks"));
                } catch (IOException e) {
                    for (JSONObject t : Store.all(true)) if ((t.optString("title") + " " + t.optString("artist") + " " + t.optString("album")).toLowerCase().contains(k.toLowerCase())) l.tracks.add(t);
                }
                break;
        }
        cache.put(id, l);
        return l;
    }

    static Load resolve(MediaItem m) throws IOException {
        String id = m.mediaId, query = m.requestMetadata.searchQuery;
        if (query != null) {
            if (query.trim().isEmpty()) {
                try { return load("hits"); } catch (IOException e) { return shuffled(load("dl:all")); }
            }
            return load("search:" + query);
        }
        int bar = id.indexOf('|');
        if (bar < 0) return load(id);
        String head = id.substring(0, bar), parent = id.substring(bar + 1);
        if (head.equals("recent")) {
            Load src = load("list:recent");
            for (int i = 0; i < src.tracks.size(); i++) if (parent.equals(src.tracks.get(i).optString("rating_key"))) src.index = i;
            return src;
        }
        Load src = cache.containsKey(parent) ? cache.get(parent) : load(parent);
        if (head.equals("shuffle")) return shuffled(src);
        Load l = copy(src);
        try { l.index = Integer.parseInt(head); } catch (NumberFormatException ignored) {}
        return l;
    }
    static Load copy(Load s) { Load l = new Load(); l.tracks = new ArrayList<>(s.tracks); l.title = s.title; l.ctx = s.ctx; l.radio = s.radio; l.autoplay = s.autoplay; return l; }
    static Load shuffled(Load s) { Load l = copy(s); Collections.shuffle(l.tracks); return l; }
}
