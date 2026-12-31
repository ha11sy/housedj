package app.housedj;

import android.app.*;
import android.content.*;
import android.net.Uri;
import android.os.*;
import android.text.InputType;
import android.webkit.*;
import android.widget.EditText;
import java.io.*;
import java.net.*;
import java.util.*;
import android.webkit.CookieManager;
import org.json.*;

public class MainActivity extends androidx.appcompat.app.AppCompatActivity implements Engine.Listener {
    static MainActivity ui;
    static final String LOCAL = "https://offline.housedj.invalid";
    Caster caster;
    WebView web; final Handler h = new Handler(Looper.getMainLooper());
    volatile String page = "";
    boolean visible, queued; int sentRev = -1;
    final Runnable poll = new Runnable() { public void run() { if (visible) { changed(); h.postDelayed(this, 2000); } } };

    @Override protected void onCreate(Bundle b) {
        super.onCreate(b);
        Api.init(this);
        ui = this;
        setVolumeControlStream(android.media.AudioManager.STREAM_MUSIC);
        try { caster = new Caster(this); } catch (Exception ignored) {}
        web = new WebView(this);
        web.setBackgroundColor(0xFF000000);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true); s.setDomStorageEnabled(true); s.setAllowFileAccess(false); s.setAllowContentAccess(false);
        s.setTextZoom(100);
        s.setUserAgentString(s.getUserAgentString() + " HouseDJAndroid/1.0");
        web.addJavascriptInterface(new Bridge(), "HouseDJNative");
        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new Client());
        setContentView(web);
        if (Build.VERSION.SDK_INT >= 33 && !Api.prefs().getBoolean("asked", false)) {
            Api.prefs().edit().putBoolean("asked", true).apply();
            requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, 1);
        }
        connect();
    }

    boolean trusted(String u) { return u != null && !Api.server().isEmpty() && (u.startsWith(Api.server() + "/") || u.startsWith(LOCAL + "/")); }
    void show(String u) { page = u; web.loadUrl(u); }

    void connect() {
        if (Api.server().isEmpty()) { show(LOCAL + "/offline.html"); askServer(); return; }
        Api.IO.execute(() -> {
            boolean up = false;
            try {
                HttpURLConnection c = (HttpURLConnection) new URL(Api.server() + "/api/ping").openConnection();
                c.setConnectTimeout(3500); c.setReadTimeout(5000);
                up = c.getResponseCode() == 200; c.disconnect();
            } catch (Exception ignored) {}
            final boolean ok = up;
            h.post(() -> { if (!isDestroyed()) show(ok ? Api.server() + "/" : LOCAL + "/offline.html"); });
        });
    }

    final class Client extends WebViewClient {
        @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
            String u = r.getUrl().toString();
            if (trusted(u) || u.equals(Api.server())) return false;
            external(u); return true;
        }
        @Override public void onPageStarted(WebView v, String u, android.graphics.Bitmap f) { page = u; sentRev = -1; }
        @Override public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
            if (r.isForMainFrame() && !r.getUrl().toString().startsWith(LOCAL)) show(LOCAL + "/offline.html");
        }
        @Override public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r) {
            Uri u = r.getUrl();
            if (!"offline.housedj.invalid".equals(u.getHost())) return null;
            String p = u.getPath() == null ? "" : u.getPath();
            try {
                if (p.startsWith("/art/")) return new WebResourceResponse("image/jpeg", null, new FileInputStream(Store.artFile(u.getLastPathSegment())));
                if (p.equals("/icon.svg")) return new WebResourceResponse("image/svg+xml", "utf-8", getAssets().open("icon.svg"));
                return new WebResourceResponse("text/html", "utf-8", getAssets().open("offline.html"));
            } catch (IOException e) { return new WebResourceResponse("text/plain", "utf-8", 404, "Not found", new HashMap<>(), new ByteArrayInputStream(new byte[0])); }
        }
    }

    void external(String u) {
        Uri uri = Uri.parse(u);
        if (!"https".equals(uri.getScheme()) && !"http".equals(uri.getScheme())) return;
        try { startActivity(new Intent(Intent.ACTION_VIEW, uri)); } catch (ActivityNotFoundException ignored) {}
    }

    void ensureService() {
        if (PlayerService.engine == null) { PlayerService.onReady = this::attach; try { startService(new Intent(this, PlayerService.class)); } catch (IllegalStateException ignored) {} }
        else attach();
    }
    void attach() { if (PlayerService.engine != null && !isDestroyed()) { sentRev = -1; changed(); } }

    void checkUpdate() {
        Api.IO.execute(() -> {
            try {
                JSONObject u = Api.get("/app");
                int code = u.optInt("versionCode");
                if (code <= getPackageManager().getPackageInfo(getPackageName(), 0).versionCode) return;
                String notes = u.optString("notes").trim();
                String msg = "Version " + u.optString("versionName") + " is ready." + (notes.isEmpty() ? "" : "\n\n" + notes);
                h.post(() -> new AlertDialog.Builder(this).setTitle("Update HouseDJ")
                        .setMessage(msg)
                        .setNegativeButton("Later", null)
                        .setPositiveButton("Install", (d, w) -> installUpdate()).show());
            } catch (Exception ignored) {}
        });
    }

    void installUpdate() {
        Api.IO.execute(() -> {
            try {
                java.io.File dir = new java.io.File(getCacheDir(), "updates"); dir.mkdirs();
                java.io.File apk = new java.io.File(dir, "HouseDJ.apk");
                java.net.HttpURLConnection c = Api.open("/downloads/HouseDJ.apk", null);
                try (java.io.InputStream in = c.getInputStream(); java.io.OutputStream out = new java.io.FileOutputStream(apk)) { Api.copy(in, out); }
                android.net.Uri uri = androidx.core.content.FileProvider.getUriForFile(this, "app.housedj.files", apk);
                Intent i = new Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
                        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK);
                h.post(() -> startActivity(i));
            } catch (Exception e) { h.post(() -> message("Couldn't download the update.")); }
        });
    }

    void syncLiked() {
        if (!Api.prefs().getBoolean("likedAuto", true) || Api.cookie().isEmpty()) return;
        if (Api.prefs().getBoolean("wifiOnly", true) && Api.metered()) return;
        Api.IO.execute(() -> {
            try {
                Store.add("liked", "Liked Songs", Api.list("/collection/liked"));
                h.post(() -> DownloadService.start(this));
            } catch (Exception ignored) {}
        });
    }

    @Override protected void onStart() { super.onStart(); visible = true; keepWebAlive(); ensureService(); h.post(poll); }
    @Override protected void onResume() { super.onResume(); keepWebAlive(); js("window.hdResume&&hdResume()"); checkUpdate(); syncLiked(); }
    @Override protected void onDestroy() {
        if (ui == this) ui = null;
        PlayerService.onReady = null;
        if (PlayerService.engine != null && PlayerService.engine.listener == this) PlayerService.engine.listener = null;
        h.removeCallbacksAndMessages(null); web.destroy(); super.onDestroy();
    }
    @Override protected void onStop() {
        visible = false; h.removeCallbacks(poll); CookieManager.getInstance().flush();
        // Keep the page running while music plays so moving playback to another device can pause the phone.
        if (PlayerService.engine != null && PlayerService.engine.playing) keepWebAlive();
        else if (web != null) { web.onPause(); web.pauseTimers(); }
        super.onStop();
    }
    void keepWebAlive() { if (web != null) { web.onResume(); web.resumeTimers(); } }
    @Override public void onBackPressed() {
        web.evaluateJavascript("window.hdBack?hdBack():false", r -> {
            if ("true".equals(r)) return;
            if (!page.startsWith(LOCAL) && web.canGoBack()) web.goBack(); else moveTaskToBack(true);
        });
    }

    void js(String code) { if (!isDestroyed()) web.evaluateJavascript(code, null); }
    @Override public void changed() {
        if (queued) return;
        queued = true;
        h.post(() -> {
            queued = false; Engine e = PlayerService.engine;
            if (e == null) return;
            boolean full = sentRev != e.rev; sentRev = e.rev;
            JSONObject st = e.state(full);
            if (caster != null) caster.paint(st);
            js("window.hdState&&hdState(" + st + ")");
        });
    }
    @Override public void message(String m) { js("window.hdMessage&&hdMessage(" + JSONObject.quote(m) + ")"); }

    void askServer() {
        EditText in = new EditText(this); in.setInputType(InputType.TYPE_TEXT_VARIATION_URI); in.setText(Api.server()); in.setSingleLine();
        new AlertDialog.Builder(this).setTitle("HouseDJ server address").setView(in).setNegativeButton("Cancel", null)
                .setPositiveButton("Connect", (d, w) -> {
                    String u = in.getText().toString().trim().replaceAll("/+$", "");
                    if (!u.startsWith("http://") && !u.startsWith("https://")) u = "http://" + u;
                    if (Uri.parse(u).getHost() == null) return;
                    if (!u.equals(Api.server())) { Api.prefs().edit().putString("server", u).putString("cookie", "").apply(); if (PlayerService.engine != null) PlayerService.engine.clearAll(); }
                    web.clearHistory(); connect();
                }).show();
    }

    void syncCookie() {
        String all = CookieManager.getInstance().getCookie(Api.server()), found = "";
        if (all != null) for (String c : all.split(";")) if (c.trim().startsWith("cpr_session=")) found = c.trim();
        if (!found.equals(Api.cookie())) { Api.prefs().edit().putString("cookie", found).apply(); Catalog.cache.clear(); }
        if (!found.isEmpty()) CookieManager.getInstance().setCookie(Api.server(), found + "; Max-Age=31536000; Path=/; HttpOnly; SameSite=Lax" + (Api.server().startsWith("https") ? "; Secure" : ""));
        CookieManager.getInstance().flush();
    }

    void run(JSONObject c) {
        Engine e = PlayerService.engine;
        if (e == null) { ensureService(); return; }
        if (c.has("ack")) e.ack = c.optLong("ack");
        long at = (long) (c.optDouble("at", 0) * 1000);
        switch (c.optString("cmd")) {
            case "hello": {
                syncCookie();
                String u = c.optString("user");
                if (!e.user.isEmpty() && !e.user.equals(u)) e.clearAll();
                Api.IO.execute(() -> { try { Api.call("/auth/renew", new JSONObject()); } catch (IOException ignored) {} });
                e.user = u; e.guest = false; e.ack = 0; sentRev = -1;
                if (!Store.all(false).isEmpty()) DownloadService.start(this);
                break;
            }
            case "sync": sentRev = -1; break;
            case "settings":
                e.cfg = c.optJSONObject("a"); Api.prefs().edit().putString("settings", e.cfg.toString()).apply();
                if (e.spare() != e.fadeOld) e.spare().clear();
                if (c.optBoolean("reload") && e.cur.item != null) { boolean go = e.playing; long p = e.pos(); e.stopCurrent(); e.playAt(e.idx, p, go, 0); }
                break;
            case "radio": Api.prefs().edit().putString("radio", c.optJSONObject("r").toString()).apply(); break;
            case "load":
                e.guest = c.optBoolean("guest"); e.repeat = Engine.repeatOf(c.optString("repeat"));
                e.setQueue(Engine.items(c.optJSONArray("queue")), c.optString("source"), c.optString("ctx"), c.optJSONObject("radio"), c.optBoolean("autoplay"));
                e.playAt(c.optInt("idx"), at, !c.optBoolean("paused"), 0);
                sentRev = c.optBoolean("local") ? e.rev : -1;
                break;
            case "update":
                e.guest = c.optBoolean("guest"); e.autoplay = c.optBoolean("autoplay"); e.repeat = Engine.repeatOf(c.optString("repeat"));
                if (c.has("radio")) e.radio = c.optJSONObject("radio");
                if (c.has("queue")) {
                    List<Engine.Item> l = Engine.items(c.optJSONArray("queue")); int i = c.optInt("idx");
                    Engine.Item now = e.now();
                    // The song may have moved on natively while this edit was in flight.
                    if (now != null && i >= 0 && i < l.size() && !l.get(i).key().equals(now.key())) {
                        int j = -1; for (int k = 0; k < l.size(); k++) if (l.get(k).key().equals(now.key()) && (j < 0 || Math.abs(k - i) < Math.abs(j - i))) j = k;
                        if (j < 0) { sentRev = -1; break; }
                        i = j; sentRev = -1;
                    }
                    if (now == null || i < 0 || i >= l.size()) break;
                    l.set(i, now);
                    e.shuffle = c.optBoolean("shuffle");
                    e.order.clear();
                    if (e.shuffle) {
                        Map<String, Deque<Engine.Item>> by = new HashMap<>();
                        for (int k = i + 1; k < l.size(); k++) by.computeIfAbsent(l.get(k).key(), x -> new ArrayDeque<>()).add(l.get(k));
                        JSONArray o = c.optJSONArray("order");
                        if (o != null) for (int k = 0; k < o.length(); k++) { Deque<Engine.Item> d = by.get(o.optString(k)); if (d != null && !d.isEmpty()) e.order.add(d.poll()); }
                    }
                    boolean stale = sentRev == -1;
                    e.update(l, i);
                    if (!stale) sentRev = e.rev;
                } else { e.saveSoon(); e.refill(); }
                break;
            case "playAt": if (c.optBoolean("skip")) e.skip(c.optInt("idx")); else e.playAt(c.optInt("idx"), at, !c.optBoolean("paused"), 0); break;
            case "play": e.resume(); break;
            case "pause": e.halt(); break;
            case "next": e.next(false); break;
            case "prev": e.prev(); break;
            case "seek": e.seek(at); break;
            case "stop": e.finish(); break;
            case "guest": e.guest = c.optBoolean("on"); break;
            case "sleep":
                e.sleepEnd = "end".equals(c.optString("v"));
                e.sleepAt = c.optInt("v") > 0 ? System.currentTimeMillis() + c.optInt("v") * 60000L : 0; break;
            case "volume": e.vol = (float) c.optDouble("v", 1); for (Engine.Deck d : e.decks) d.apply(); break;
            case "rate": e.rate(c.optString("key"), c.optDouble("v")); break;
            case "logout":
                e.clearAll(); e.user = ""; Api.prefs().edit().putString("cookie", "").apply(); Catalog.cache.clear();
                new File(getFilesDir(), "pending.json").delete(); break;
        }
        changed();
    }

    final class Bridge {
        @JavascriptInterface public void send(String s) { if (!trusted(page)) return; JSONObject c = Api.obj(s); h.post(() -> run(c)); }
        @JavascriptInterface public String downloads() { return trusted(page) ? Store.summary().toString() : "{}"; }
        @JavascriptInterface public void download(String id, String title, String tracks) {
            if (!trusted(page)) return;
            Store.add(id, title, Api.arr(tracks)); h.post(() -> DownloadService.start(MainActivity.this));
        }
        @JavascriptInterface public void removeDownload(String id, String key) { if (trusted(page)) Store.remove(id.isEmpty() ? null : id, key.isEmpty() ? null : key); }
        @JavascriptInterface public void retryDownloads() { h.post(() -> DownloadService.start(MainActivity.this)); }
        @JavascriptInterface public void open(String u) { h.post(() -> external(u)); }
        @JavascriptInterface public void reconnect() { h.post(MainActivity.this::connect); }
        @JavascriptInterface public void offline() { h.post(() -> show(LOCAL + "/offline.html")); }
        @JavascriptInterface public void server() { h.post(MainActivity.this::askServer); }
        @JavascriptInterface public String serverUrl() { return Api.server(); }
        @JavascriptInterface public void cast() { h.post(() -> { if (caster != null) caster.pick(); else message("Casting isn't available on this phone."); }); }
        @JavascriptInterface public boolean casting() { return caster != null && caster.session != null; }
        @JavascriptInterface public String castName() { return caster == null ? "" : caster.name(); }
        @JavascriptInterface public void yieldCast() { h.post(() -> { if (caster != null) caster.leave(false); }); }
        @JavascriptInterface public void device(String id) { if (trusted(page) && id != null && id.length() <= 64) Api.prefs().edit().putString("device", id).apply(); }
        @JavascriptInterface public String eq() { return Eq.describe().toString(); }
        @JavascriptInterface public void setEq(String s) { Api.prefs().edit().putString("eq", s).apply(); Eq.applyAll(); }
        @JavascriptInterface public void setFlag(String k, boolean on) {
            Api.prefs().edit().putBoolean(k, on).apply();
            if (on) h.post(MainActivity.this::syncLiked);
        }
        @JavascriptInterface public boolean flag(String k, boolean d) { return Api.prefs().getBoolean(k, d); }
        @JavascriptInterface public void note(String title, String text) {
            h.post(() -> {
                NotificationManager nm = getSystemService(NotificationManager.class);
                nm.createNotificationChannel(new NotificationChannel("notes", "HouseDJ", NotificationManager.IMPORTANCE_DEFAULT));
                nm.notify(8, new Notification.Builder(MainActivity.this, "notes").setSmallIcon(R.drawable.ic_note).setContentTitle(title).setContentText(text).setAutoCancel(true)
                        .setContentIntent(PendingIntent.getActivity(MainActivity.this, 8, new Intent(MainActivity.this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE)).build());
            });
        }
        @JavascriptInterface public void output() {
            h.post(() -> {
                try { startActivity(new Intent("com.android.settings.panel.action.MEDIA_OUTPUT").putExtra("com.android.settings.panel.extra.PACKAGE_NAME", getPackageName())); }
                catch (Exception e) { try { startActivity(new Intent(android.provider.Settings.ACTION_BLUETOOTH_SETTINGS)); } catch (Exception ignored) {} }
            });
        }
    }
}
