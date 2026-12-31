package app.housedj;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.ConnectivityManager;
import android.net.Uri;
import java.io.*;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.*;
import org.json.*;

final class Api {
    static final String DEFAULT = "";
    static final ExecutorService IO = Executors.newFixedThreadPool(4);
    static final ExecutorService REPORTS = Executors.newSingleThreadExecutor();
    static Context ctx;

    static void init(Context c) { ctx = c.getApplicationContext(); }
    static SharedPreferences prefs() { return ctx.getSharedPreferences("housedj", 0); }
    static String server() { return prefs().getString("server", DEFAULT); }
    static String cookie() { return prefs().getString("cookie", ""); }
    static JSONObject settings() { return obj(prefs().getString("settings", "{}")); }

    static JSONObject obj(String s) { try { return new JSONObject(s); } catch (Exception e) { return new JSONObject(); } }
    static JSONArray arr(String s) { try { return new JSONArray(s); } catch (Exception e) { return new JSONArray(); } }
    static JSONObject put(JSONObject o, String k, Object v) { try { o.put(k, v == null ? JSONObject.NULL : v); } catch (JSONException ignored) {} return o; }
    static JSONObject json(Object... kv) { JSONObject o = new JSONObject(); for (int i = 0; i < kv.length; i += 2) put(o, (String) kv[i], kv[i + 1]); return o; }

    static HttpURLConnection open(String path, JSONObject body) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(server() + "/api" + path).openConnection();
        c.setConnectTimeout(6000); c.setReadTimeout(60000);
        c.setRequestProperty("Cookie", cookie());
        if (body != null) {
            c.setRequestMethod("POST"); c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            try (OutputStream o = c.getOutputStream()) { o.write(body.toString().getBytes(StandardCharsets.UTF_8)); }
        }
        int code = c.getResponseCode();
        if (code >= 400) { c.disconnect(); throw new IOException("HTTP " + code); }
        return c;
    }
    static byte[] bytes(InputStream in) throws IOException {
        try (in) { ByteArrayOutputStream b = new ByteArrayOutputStream(); copy(in, b); return b.toByteArray(); }
    }
    static void copy(InputStream in, OutputStream out) throws IOException {
        byte[] buf = new byte[65536]; int n;
        while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
    }
    static String call(String path, JSONObject body) throws IOException {
        return new String(bytes(open(path, body).getInputStream()), StandardCharsets.UTF_8);
    }
    static JSONObject get(String p) throws IOException { return obj(call(p, null)); }
    static JSONArray list(String p) throws IOException { return arr(call(p, null)); }
    static JSONObject post(String p, JSONObject b) throws IOException { return obj(call(p, b)); }

    static boolean metered() { return ((ConnectivityManager) ctx.getSystemService(Context.CONNECTIVITY_SERVICE)).isActiveNetworkMetered(); }
    static int quality() { JSONObject s = settings(); return metered() ? s.optInt("mobile", 128) : s.optInt("quality", 0); }
    static String stream(String key, int br) { return server() + "/api/stream/" + key + (br > 0 ? "?transcode=true&bitrate=" + br : ""); }
    static String artKey(JSONObject t) { String a = t.optString("album_key"); return a.isEmpty() ? t.optString("rating_key") : a; }
    static Uri art(String key) { return Uri.parse("content://app.housedj.art/" + key); }

    static String read(File f, String d) { try { return new String(bytes(new FileInputStream(f)), StandardCharsets.UTF_8); } catch (IOException e) { return d; } }
    static synchronized void write(File f, String s) {
        File tmp = new File(f.getPath() + ".tmp");
        try (FileOutputStream o = new FileOutputStream(tmp)) { o.write(s.getBytes(StandardCharsets.UTF_8)); } catch (IOException e) { return; }
        tmp.renameTo(f);
    }

    /** Report playback; plays heard offline are kept and sent later. */
    static void report(JSONObject body) {
        REPORTS.execute(() -> {
            File f = new File(ctx.getFilesDir(), "pending.json");
            JSONArray pending = arr(read(f, "[]"));
            try {
                while (pending.length() > 0) {
                    JSONObject old = pending.optJSONObject(0);
                    try { call("/player/scrobble", old); put(old, "scrobble", false); put(old, "state", "stopped"); call("/player/scrobble", old); }
                    catch (IOException e) { if (!"HTTP 404".equals(e.getMessage()) && !"HTTP 422".equals(e.getMessage())) throw e; }
                    pending.remove(0);
                }
                call("/player/scrobble", body);
            } catch (IOException e) {
                if (body.optBoolean("scrobble") && pending.length() < 500) pending.put(body);
            }
            write(f, pending.toString());
        });
    }
}
