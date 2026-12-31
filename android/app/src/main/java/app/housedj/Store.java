package app.housedj;

import java.io.File;
import java.util.*;
import org.json.*;

/** Offline downloads: groups of tracks plus one audio file per track. */
final class Store {
    private static JSONArray groups;
    static File dir() { File d = new File(Api.ctx.getFilesDir(), "music"); d.mkdirs(); return d; }
    static File file(String key) { return new File(dir(), key.replaceAll("\\D", "") + ".audio"); }
    static File artFile(String key) { return new File(dir(), key.replaceAll("\\D", "") + ".jpg"); }
    static boolean has(String key) { return file(key).exists(); }

    static synchronized JSONArray groups() {
        if (groups == null) groups = Api.arr(Api.read(new File(dir(), "index.json"), "[]"));
        return groups;
    }
    static synchronized void save() { Api.write(new File(dir(), "index.json"), groups().toString()); }
    static synchronized JSONObject find(String id) {
        for (int i = 0; i < groups().length(); i++) if (id.equals(groups().optJSONObject(i).optString("id"))) return groups().optJSONObject(i);
        return null;
    }
    static synchronized void add(String id, String title, JSONArray tracks) {
        JSONObject g = find(id);
        if (g == null) { g = Api.json("id", id, "title", title, "tracks", new JSONArray()); groups().put(g); }
        JSONArray have = g.optJSONArray("tracks");
        Set<String> keys = new HashSet<>();
        for (int i = 0; i < have.length(); i++) keys.add(have.optJSONObject(i).optString("rating_key"));
        for (int i = 0; i < tracks.length(); i++) if (keys.add(tracks.optJSONObject(i).optString("rating_key"))) have.put(tracks.optJSONObject(i));
        save();
    }
    static synchronized List<JSONObject> all(boolean done) {
        Map<String, JSONObject> out = new LinkedHashMap<>();
        for (int i = 0; i < groups().length(); i++) {
            JSONArray ts = groups().optJSONObject(i).optJSONArray("tracks");
            for (int j = 0; j < ts.length(); j++) {
                JSONObject t = ts.optJSONObject(j); String k = t.optString("rating_key");
                if (has(k) == done) out.putIfAbsent(k, t);
            }
        }
        return new ArrayList<>(out.values());
    }
    static synchronized List<JSONObject> tracks(String id) {
        List<JSONObject> out = new ArrayList<>();
        if ("all".equals(id)) return all(true);
        JSONObject g = find(id); if (g == null) return out;
        JSONArray ts = g.optJSONArray("tracks");
        for (int i = 0; i < ts.length(); i++) if (has(ts.optJSONObject(i).optString("rating_key"))) out.add(ts.optJSONObject(i));
        return out;
    }
    static File infoFile(String key) { return new File(dir(), key.replaceAll("\\D", "") + ".info"); }
    static JSONObject info(String key) { File f = infoFile(key); return f.exists() ? Api.obj(Api.read(f, "{}")) : null; }
    static synchronized void remove(String id, String key) {
        JSONArray keep = new JSONArray();
        for (int i = 0; i < groups().length(); i++) {
            JSONObject g = groups().optJSONObject(i);
            if (id != null && id.equals(g.optString("id"))) continue;
            if (key != null) {
                JSONArray ts = g.optJSONArray("tracks"), left = new JSONArray();
                for (int j = 0; j < ts.length(); j++) if (!key.equals(ts.optJSONObject(j).optString("rating_key"))) left.put(ts.opt(j));
                Api.put(g, "tracks", left);
            }
            if (g.optJSONArray("tracks").length() > 0) keep.put(g);
        }
        groups = keep; save();
        Set<String> used = new HashSet<>();
        for (boolean d : new boolean[]{true, false}) for (JSONObject t : all(d)) { used.add(file(t.optString("rating_key")).getName()); used.add(infoFile(t.optString("rating_key")).getName()); used.add(artFile(Api.artKey(t)).getName()); }
        for (File f : dir().listFiles()) if ((f.getName().endsWith(".audio") || f.getName().endsWith(".jpg") || f.getName().endsWith(".info")) && !used.contains(f.getName())) f.delete();
    }
    static synchronized JSONObject summary() {
        JSONArray out = new JSONArray();
        for (int i = 0; i < groups().length(); i++) {
            JSONObject g = groups().optJSONObject(i);
            out.put(Api.json("id", g.optString("id"), "title", g.optString("title"), "total", g.optJSONArray("tracks").length(),
                    "tracks", new JSONArray(tracks(g.optString("id")))));
        }
        long size = 0; for (File f : dir().listFiles()) size += f.length();
        return Api.json("groups", out, "bytes", size, "pending", all(false).size(), "active", DownloadService.running, "error", DownloadService.error);
    }
}
