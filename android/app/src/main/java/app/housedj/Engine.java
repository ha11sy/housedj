package app.housedj;

import android.content.*;
import android.media.*;
import android.net.Uri;
import android.os.*;
import androidx.media3.common.*;
import androidx.media3.common.AudioAttributes;
import androidx.media3.datasource.*;
import androidx.media3.exoplayer.ExoPlayer;
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory;
import androidx.media3.extractor.DefaultExtractorsFactory;
import com.google.common.util.concurrent.*;
import java.io.*;
import java.util.*;
import org.json.*;

/** Owns the queue and two decks for crossfading. Presents itself as one Player to Android. */
final class Engine extends SimpleBasePlayer {
    interface Listener { void changed(); void message(String m); }

    static final class Item {
        final JSONObject t; final long uid; MediaItemData data;
        Item(JSONObject t) { this.t = t; uid = ++seq; }
        String key() { return t.optString("rating_key"); }
        MediaItemData data() {
            if (data == null) {
                long d = t.optLong("duration");
                data = new MediaItemData.Builder(uid).setMediaItem(Catalog.track(t, "q|" + uid)).setIsSeekable(true)
                        .setDurationUs(d > 0 ? d * 1000 : C.TIME_UNSET).build();
            }
            return data;
        }
    }
    static long seq;

    final class Deck implements Player.Listener {
        final ExoPlayer p;
        Item item; String id; int br; long offset, heard, lastTick, lastReport;
        boolean local, started, scrobbled; float gain = 1, mix = 1;
        Deck(Context c) {
            DefaultHttpDataSource.Factory http = new DefaultHttpDataSource.Factory().setReadTimeoutMs(30000).setAllowCrossProtocolRedirects(true);
            DataSource.Factory ds = new DefaultDataSource.Factory(c, new ResolvingDataSource.Factory(http,
                    spec -> spec.withAdditionalHeaders(Collections.singletonMap("Cookie", Api.cookie()))));
            p = new ExoPlayer.Builder(c).setMediaSourceFactory(new DefaultMediaSourceFactory(ds,
                    new DefaultExtractorsFactory().setConstantBitrateSeekingEnabled(true))).setWakeMode(C.WAKE_MODE_NETWORK).build();
            p.setAudioAttributes(ATTRS, false);
            p.addListener(this);
            p.addListener(new Player.Listener() {
                @Override public void onAudioSessionIdChanged(int id) { Eq.attach(id); }
            });
        }
        void load(Item it, long at) {
            item = it; id = UUID.randomUUID().toString().replace("-", ""); heard = 0; lastTick = at; lastReport = 0;
            started = scrobbled = false; mix = 1;
            local = Store.has(it.key()); br = local ? 0 : Api.quality();
            boolean level = cfg.optBoolean("level", true);
            gain = level ? 0.8f : 1; apply();
            open(at);
            if (level) {
                String pid = id, k = it.key();
                Api.IO.execute(() -> {
                    JSONObject info = Store.info(k);
                    if (info == null) try { info = Api.get("/audio/" + k); } catch (IOException e) { return; }
                    double g = info.optDouble("gain", Double.NaN);
                    float f = Double.isNaN(g) ? 0.8f : (float) Math.min(1, Math.pow(10, (g + 4) / 20));
                    h.post(() -> { if (pid.equals(id)) { gain = f; apply(); } });
                });
            }
        }
        void open(long at) {
            offset = 0;
            if (br > 0) {
                offset = at / 1000 * 1000;
                p.setMediaItem(MediaItem.fromUri(Api.stream(item.key(), br) + "&offset=" + offset / 1000));
            } else {
                Uri u = local ? Uri.fromFile(Store.file(item.key())) : Uri.parse(Api.stream(item.key(), 0));
                p.setMediaItem(MediaItem.fromUri(u), at);
            }
            p.prepare();
        }
        long pos() { return offset + Math.max(0, p.getCurrentPosition()); }
        long dur() {
            long d = item.t.optLong("duration"), real = p.getDuration();
            if (br == 0 && real != C.TIME_UNSET && real > 0) return real;
            return d;
        }
        void apply() { p.setVolume(Math.max(0, Math.min(1, vol * duck * gain * mix))); }
        void clear() { item = null; id = null; p.stop(); p.clearMediaItems(); p.setPlayWhenReady(false); }
        void report(String state, boolean scrobble) {
            if (item == null) return;
            lastReport = SystemClock.elapsedRealtime();
            Api.report(Api.json("rating_key", item.key(), "play_id", id, "state", state, "time_ms", pos(), "duration_ms", dur(), "scrobble", scrobble));
        }
        @Override public void onPlaybackStateChanged(int s) {
            if (this != cur || item == null) return;
            if (s == STATE_ENDED) ended(); else changed();
        }
        @Override public void onIsPlayingChanged(boolean on) {
            if (this != cur || item == null || !on) return;
            errors = 0;
            if (!started) { started = true; report("playing", false); }
            if (fadeOld != null && fadeStart == 0) fadeStart = SystemClock.elapsedRealtime();
        }
        @Override public void onPlayerError(PlaybackException e) {
            if (item == null) return;
            if (this != cur) { if (this == fadeOld) endFade(); else { failedPre = item; clear(); } return; }
            if (br == 0 && !local) { br = 320; open(lastTick); return; }
            say("Couldn't play \"" + item.t.optString("title") + "\"");
            int n = nextIndex();
            if (++errors < 3 && n >= 0 && !guest) playAt(n, 0, true, 0);
            else { resumeAt = lastTick; clear(); setPlaying(false); changed(); }
        }
    }

    static final AudioAttributes ATTRS = new AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build();
    final Context ctx; final Handler h = new Handler(Looper.getMainLooper());
    final Deck[] decks; Deck cur, fadeOld; Item failedPre;
    long fadeStart, fadeLen;
    List<Item> q = new ArrayList<>(); List<Item> order = new ArrayList<>();
    List<MediaItemData> timeline = new ArrayList<>();
    int idx = -1, repeat = REPEAT_MODE_OFF, gen, rev, errors;
    long ack, resumeAt, sleepAt;
    boolean playing, autoplay, shuffle, guest, refilling, waiting, sleepEnd, resumeOnFocus;
    float vol = 1, duck = 1;
    String source = "", ctxId = "", user = "";
    JSONObject radio, cfg = Api.settings();
    Listener listener;
    Catalog.Load pending;

    final AudioManager am; final AudioFocusRequest focus;
    final BroadcastReceiver noisy = new BroadcastReceiver() { public void onReceive(Context c, Intent i) { halt(); } };
    final Runnable tick = this::tick, saver = this::save;

    Engine(Context c) {
        super(Looper.getMainLooper());
        ctx = c;
        decks = new Deck[]{new Deck(c), new Deck(c)}; cur = decks[0];
        am = (AudioManager) c.getSystemService(Context.AUDIO_SERVICE);
        focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                .setAudioAttributes(new android.media.AudioAttributes.Builder().setUsage(android.media.AudioAttributes.USAGE_MEDIA)
                        .setContentType(android.media.AudioAttributes.CONTENT_TYPE_MUSIC).build())
                .setOnAudioFocusChangeListener(this::onFocus, h).build();
        IntentFilter f = new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY);
        if (Build.VERSION.SDK_INT >= 33) c.registerReceiver(noisy, f, Context.RECEIVER_NOT_EXPORTED); else c.registerReceiver(noisy, f);
        restore();
    }

    void onFocus(int f) {
        if (f == AudioManager.AUDIOFOCUS_LOSS) { resumeOnFocus = false; halt(); }
        else if (f == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) { if (playing) { resumeOnFocus = true; setPlaying(false); changed(); } }
        else if (f == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK) { duck = 0.3f; for (Deck d : decks) d.apply(); }
        else if (f == AudioManager.AUDIOFOCUS_GAIN) {
            duck = 1; for (Deck d : decks) d.apply();
            if (resumeOnFocus) { resumeOnFocus = false; if (cur.item != null) { setPlaying(true); changed(); } }
        }
    }

    /* ---------- state ---------- */
    Item now() { return idx >= 0 && idx < q.size() ? q.get(idx) : null; }
    long pos() { return cur.item != null ? cur.pos() : resumeAt; }
    long dur() { return cur.item != null ? cur.dur() : now() != null ? now().t.optLong("duration") : 0; }
    int nextIndex() { return idx + 1 < q.size() ? idx + 1 : repeat == REPEAT_MODE_ALL && !q.isEmpty() ? 0 : -1; }
    Deck spare() { return cur == decks[0] ? decks[1] : decks[0]; }
    void say(String m) { if (listener != null) listener.message(m); }
    void changed() { invalidateState(); NowWidget.paint(ctx); if (listener != null) listener.changed(); }
    void queueChanged() {
        rev++;
        List<MediaItemData> l = new ArrayList<>(q.size());
        for (Item i : q) l.add(i.data());
        timeline = l;
        Deck s = spare();
        if (s != fadeOld && s.item != null && (nextIndex() < 0 || q.get(nextIndex()) != s.item)) s.clear();
        saveSoon();
    }
    void saveSoon() { h.removeCallbacks(saver); h.postDelayed(saver, 1000); }

    void setPlaying(boolean on) {
        if (on && !playing) {
            if (am.requestAudioFocus(focus) == AudioManager.AUDIOFOCUS_REQUEST_FAILED) on = false;
        }
        boolean was = playing; playing = on;
        if (cur.item != null) {
            cur.p.setPlayWhenReady(on);
            if (cur.started && was != on) cur.report(on ? "playing" : "paused", false);
        }
        h.removeCallbacks(tick);
        if (on) h.postDelayed(tick, 100);
        else { endFade(); saveSoon(); }
    }
    void stopCurrent() {
        endFade();
        if (cur.item != null) { if (cur.started) cur.report("stopped", false); cur.clear(); }
        spare().clear();
    }

    /* ---------- controls ---------- */
    void playAt(int i, long at, boolean go, long fade) {
        if (i < 0 || i >= q.size()) return;
        Item it = q.get(i);
        endFade(); waiting = false; resumeAt = 0; failedPre = null;
        Deck s = spare();
        if (s.item != it || at > 0) { s.clear(); if (fade > 0 && at == 0) s.load(it, at); }
        if (s.item == it) {
            Deck old = cur;
            if (old.item != null && old.started) old.report("stopped", false);
            cur = s;
            if (fade > 0 && old.item != null && old.p.isPlaying()) {
                fadeOld = old; fadeLen = fade; fadeStart = 0; cur.mix = 0; cur.apply();
            } else old.clear();
        } else {
            stopCurrent(); cur.load(it, at);
        }
        idx = i;
        cur.p.setPlayWhenReady(false);
        playing = false;
        setPlaying(go);
        saveSoon(); changed(); refill();
    }
    Caster cast() {
        MainActivity a = MainActivity.ui;
        return a != null && a.caster != null && a.caster.live() && !a.caster.syncing ? a.caster : null;
    }
    void silence() { resumeOnFocus = false; waiting = false; setPlaying(false); am.abandonAudioFocusRequest(focus); changed(); }
    void pointAt(int i) {
        if (i < 0 || i >= q.size()) return;
        silence(); idx = i; resumeAt = 0; queueChanged(); changed();
    }
    void resume() {
        Caster c = cast(); if (c != null) { c.play(); return; }
        if (now() == null) return;
        resumeOnFocus = false;
        if (cur.item == null) playAt(idx, resumeAt, true, 0); else { setPlaying(true); changed(); }
    }
    void halt() {
        Caster c = cast(); if (c != null) { c.pause(); return; }
        resumeOnFocus = false; waiting = false; setPlaying(false); am.abandonAudioFocusRequest(focus); changed();
    }
    long skipFade() { long cf = cfg.optInt("crossfade", 6) * 1000L; return cf > 0 && playing && !guest ? Math.min(1500, cf) : 0; }
    void skip(int i) { playAt(i, 0, true, skipFade()); }
    void next(boolean auto) {
        Caster c = cast(); if (c != null) { c.next(); return; }
        int n = idx + 1 < q.size() ? idx + 1 : repeat != REPEAT_MODE_OFF && !q.isEmpty() ? 0 : -1;
        if (n >= 0) { if (auto) playAt(n, 0, true, 0); else skip(n); }
        else if (autoplay && now() != null) { waiting = true; refill(); changed(); }
        else if (auto) finish();
    }
    void prev() { Caster c = cast(); if (c != null) { c.prev(); return; } if (pos() > 3000 || idx <= 0) seek(0); else skip(idx - 1); }
    void finish() { stopCurrent(); resumeAt = 0; halt(); }
    void ended() {
        if (guest) { finish(); return; }
        if (sleepEnd) { sleepEnd = false; finish(); }
        else if (repeat == REPEAT_MODE_ONE) playAt(idx, 0, true, 0);
        else next(true);
    }
    void seek(long ms) {
        Caster c = cast(); if (c != null) { c.seek(ms); return; }
        ms = Math.max(0, ms);
        endFade();
        if (cur.item == null) resumeAt = ms;
        else {
            cur.lastTick = ms;
            if (cur.br > 0 || (cur.p.getPlaybackState() == STATE_READY && !cur.p.isCurrentMediaItemSeekable())) {
                if (cur.br == 0 && !cur.local) cur.br = 320;
                if (cur.br > 0) cur.open(ms); else cur.p.seekTo(ms);
            } else cur.p.seekTo(ms);
        }
        changed();
    }
    void endFade() {
        if (fadeOld == null) return;
        fadeOld.clear(); fadeOld = null; fadeStart = 0; cur.mix = 1; cur.apply();
    }

    void tick() {
        if (!playing) return;
        h.postDelayed(tick, 80);
        long clock = SystemClock.elapsedRealtime();
        if (sleepAt > 0 && System.currentTimeMillis() >= sleepAt) { sleepAt = 0; halt(); return; }
        if (fadeOld != null) {
            if (fadeStart == 0 && (cur.p.isPlaying() || !fadeOld.p.isPlaying())) fadeStart = clock;
            if (fadeStart > 0) {
                double x = Math.min(1, (clock - fadeStart) / (double) fadeLen);
                cur.mix = (float) Math.sin(x * Math.PI / 2); fadeOld.mix = (float) Math.cos(x * Math.PI / 2);
                cur.apply(); fadeOld.apply();
                if (x >= 1) endFade();
            }
        }
        if (cur.item == null || !cur.p.isPlaying()) return;
        long c = cur.pos(), d = cur.dur(), delta = c - cur.lastTick; cur.lastTick = c;
        if (delta > 0 && delta < 2000) cur.heard += delta;
        double limit = Math.min(d * cfg.optDouble("scrobble_fraction", 0.5), cfg.optLong("scrobble_max_ms", 240000));
        if (!cur.scrobbled && limit > 0 && cur.heard >= limit) { cur.scrobbled = true; cur.report("playing", true); }
        else if (clock - cur.lastReport > 15000) { cur.report("playing", false); saveSoon(); }

        if (d <= 0 || fadeOld != null) return;
        long cf = cfg.optInt("crossfade", 6) * 1000L, left = d - c;
        Deck s = spare(); int n = nextIndex();
        if (n < 0 || repeat == REPEAT_MODE_ONE || guest || sleepEnd || !(cfg.optBoolean("gapless", true) || cf > 0)) { if (s.item != null) s.clear(); return; }
        if (s.item == null && left < cf + 15000 && failedPre != q.get(n)) s.load(q.get(n), 0);
        if (s.item == null) return;
        if (cf > 0 && left <= cf && d > cf * 3) playAt(n, 0, true, Math.max(500, Math.min(cf, left)));
        else if (left < 120 && s.p.getPlaybackState() == STATE_READY) playAt(n, 0, true, 0);
    }

    /* ---------- queue ---------- */
    static List<Item> items(JSONArray a) {
        List<Item> l = new ArrayList<>();
        if (a != null) for (int i = 0; i < a.length(); i++) if (a.optJSONObject(i) != null) l.add(new Item(a.optJSONObject(i)));
        return l;
    }
    static JSONArray tracks(List<Item> l) { JSONArray a = new JSONArray(); for (Item i : l) a.put(i.t); return a; }

    void setQueue(List<Item> l, String src, String c, JSONObject r, boolean auto) {
        stopCurrent(); gen++;
        q = new ArrayList<>(l); idx = -1; source = src; ctxId = c; radio = r; autoplay = auto;
        refilling = waiting = shuffle = false; errors = 0; order.clear();
        queueChanged();
    }
    void update(List<Item> l, int i) { q = new ArrayList<>(l); idx = i; queueChanged(); changed(); refill(); }
    void setShuffle(boolean on) {
        if (now() == null || on == shuffle) return;
        shuffle = on;
        List<Item> up = new ArrayList<>(q.subList(idx + 1, q.size())), out = new ArrayList<>(q.subList(0, idx + 1));
        if (on) { order = new ArrayList<>(up); Collections.shuffle(up); out.addAll(up); }
        else {
            Set<Item> was = new HashSet<>(order), left = new HashSet<>(up);
            for (Item i : up) if (!was.contains(i)) out.add(i);
            for (Item i : order) if (left.contains(i)) out.add(i);
        }
        update(out, idx);
    }
    void clearAll() { setQueue(new ArrayList<>(), "", "", null, false); halt(); resumeAt = 0; }

    void refill() {
        if (!autoplay || refilling || now() == null || repeat != REPEAT_MODE_OFF || guest) { if (waiting && !refilling) { waiting = false; finish(); } return; }
        if (q.size() - 1 - idx > cfg.optInt("refill_threshold", 3)) return;
        refilling = true; final int g = gen;
        Item last = q.get(q.size() - 1);
        for (int i = q.size() - 1; i >= Math.max(0, q.size() - 10); i--) if (q.get(i).t.optBoolean("analyzed", true)) { last = q.get(i); break; }
        JSONArray ex = new JSONArray(), ra = new JSONArray();
        for (int i = Math.max(0, q.size() - 2000); i < q.size(); i++) ex.put(q.get(i).key());
        for (int i = Math.max(0, q.size() - 10); i < q.size(); i++) ra.put(q.get(i).t.optString("artist"));
        JSONObject body = Catalog.radioRequest(radio != null && "shuffle".equals(radio.optString("mode")) ? null : last.key());
        Api.put(body, "include_seed", false); Api.put(body, "limit", Math.min(25, body.optInt("limit", 25)));
        Api.put(body, "exclude_keys", ex); Api.put(body, "recent_artists", ra);
        Api.IO.execute(() -> {
            JSONArray got = null;
            try { got = Api.post("/radio/generate", body).optJSONArray("tracks"); } catch (IOException ignored) {}
            final JSONArray r = got;
            h.post(() -> {
                if (g != gen) return;
                refilling = false;
                if (r == null) say("Couldn't extend the queue.");
                List<Item> add = items(r);
                if (!add.isEmpty() && autoplay) {
                    q.addAll(add); queueChanged();
                    if (waiting) { playAt(idx + 1, 0, true, 0); return; }
                } else if (waiting) { waiting = false; if (cur.item == null || cur.p.getPlaybackState() == STATE_ENDED) { finish(); return; } }
                changed();
            });
        });
    }

    void rate(String key, double v) {
        for (Item i : q) if (i.key().equals(key)) Api.put(i.t, "user_rating", v);
        saveSoon();
    }

    /* ---------- persistence ---------- */
    File file() { return new File(ctx.getFilesDir(), "queue.json"); }
    JSONObject meta() {
        return Api.json("source", source, "ctx", ctxId, "radio", radio, "autoplay", autoplay, "shuffle", shuffle,
                "repeat", repeat == REPEAT_MODE_ONE ? "one" : repeat == REPEAT_MODE_ALL ? "all" : "off");
    }
    static int repeatOf(String r) { return "one".equals(r) ? REPEAT_MODE_ONE : "all".equals(r) ? REPEAT_MODE_ALL : REPEAT_MODE_OFF; }
    void save() {
        int from = Math.max(0, idx - 20);
        JSONObject o = meta();
        Api.put(o, "queue", tracks(q.subList(from, Math.min(q.size(), from + 500))));
        Api.put(o, "idx", idx - from); Api.put(o, "pos", pos()); Api.put(o, "user", user);
        String s = o.toString();
        Api.IO.execute(() -> Api.write(file(), s));
    }
    void restore() {
        JSONObject o = Api.obj(Api.read(file(), "{}"));
        user = o.optString("user");
        List<Item> l = items(o.optJSONArray("queue")); int i = o.optInt("idx", -1);
        if (i < 0 || i >= l.size()) return;
        q = l; idx = i; source = o.optString("source"); ctxId = o.optString("ctx"); radio = o.optJSONObject("radio");
        autoplay = o.optBoolean("autoplay"); repeat = repeatOf(o.optString("repeat")); resumeAt = o.optLong("pos");
        queueChanged();
    }
    JSONObject state(boolean full) {
        JSONObject o = meta();
        Api.put(o, "ack", ack); Api.put(o, "rev", rev); Api.put(o, "idx", idx); Api.put(o, "pos", pos() / 1000.0); Api.put(o, "dur", dur() / 1000.0);
        Api.put(o, "playing", playing); Api.put(o, "moving", cur.item != null && cur.p.isPlaying());
        Api.put(o, "active", cur.item != null || resumeAt > 0); Api.put(o, "sleep", sleepEnd || sleepAt > 0);
        if (full) Api.put(o, "queue", tracks(q));
        return o;
    }

    /* ---------- Player for the media session ---------- */
    static final Commands CMDS = new Commands.Builder().addAll(COMMAND_PLAY_PAUSE, COMMAND_PREPARE, COMMAND_STOP,
            COMMAND_SEEK_TO_DEFAULT_POSITION, COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM, COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM, COMMAND_SEEK_TO_PREVIOUS,
            COMMAND_SEEK_TO_NEXT_MEDIA_ITEM, COMMAND_SEEK_TO_NEXT, COMMAND_SEEK_TO_MEDIA_ITEM, COMMAND_SET_SHUFFLE_MODE, COMMAND_SET_REPEAT_MODE,
            COMMAND_GET_CURRENT_MEDIA_ITEM, COMMAND_GET_TIMELINE, COMMAND_GET_METADATA, COMMAND_SET_MEDIA_ITEM, COMMAND_CHANGE_MEDIA_ITEMS,
            COMMAND_GET_AUDIO_ATTRIBUTES, COMMAND_RELEASE).build();

    @Override protected State getState() {
        State.Builder b = new State.Builder().setAvailableCommands(CMDS).setAudioAttributes(ATTRS)
                .setPlayWhenReady(playing, PLAY_WHEN_READY_CHANGE_REASON_USER_REQUEST).setRepeatMode(repeat).setShuffleModeEnabled(shuffle)
                .setMaxSeekToPreviousPositionMs(3000);
        if (now() == null) return b.setPlaybackState(STATE_IDLE).setPlayWhenReady(false, PLAY_WHEN_READY_CHANGE_REASON_USER_REQUEST).build();
        int st = cur.item == null ? STATE_READY : waiting || cur.p.getPlaybackState() != STATE_READY ? STATE_BUFFERING : STATE_READY;
        return b.setPlaylist(timeline).setCurrentMediaItemIndex(idx).setPlaybackState(st).setIsLoading(st == STATE_BUFFERING)
                .setContentPositionMs(this::pos).build();
    }
    static ListenableFuture<?> done() { return Futures.immediateVoidFuture(); }
    @Override protected ListenableFuture<?> handleSetPlayWhenReady(boolean on) { if (on) resume(); else halt(); return done(); }
    @Override protected ListenableFuture<?> handlePrepare() { return done(); }
    @Override protected ListenableFuture<?> handleStop() { halt(); return done(); }
    @Override protected ListenableFuture<?> handleSetRepeatMode(int m) { repeat = m; saveSoon(); changed(); return done(); }
    @Override protected ListenableFuture<?> handleSetShuffleModeEnabled(boolean on) { setShuffle(on); return done(); }
    @Override protected ListenableFuture<?> handleSeek(int i, long ms, int cmd) {
        if (i == C.INDEX_UNSET) { if (cmd == COMMAND_SEEK_TO_NEXT || cmd == COMMAND_SEEK_TO_NEXT_MEDIA_ITEM) next(false); }
        else if (cmd == COMMAND_SEEK_IN_CURRENT_MEDIA_ITEM || (i == idx && cmd != COMMAND_SEEK_TO_MEDIA_ITEM)) seek(ms == C.TIME_UNSET ? 0 : ms);
        else skip(i);
        return done();
    }
    @Override protected ListenableFuture<?> handleSetMediaItems(List<MediaItem> l, int i, long ms) {
        Catalog.Load ld = pending; pending = null;
        if (ld != null && !ld.tracks.isEmpty()) {
            if (ld.resume) { if (cur.item == null && now() != null) playAt(idx, resumeAt, false, 0); }
            else { guest = false; setQueue(items(new JSONArray(ld.tracks)), ld.title, ld.ctx, ld.radio, ld.autoplay); playAt(Math.max(0, Math.min(i, q.size() - 1)), 0, playing, 0); }
        }
        return done();
    }
    @Override protected ListenableFuture<?> handleAddMediaItems(int i, List<MediaItem> l) { return done(); }
    @Override protected ListenableFuture<?> handleMoveMediaItems(int a, int b, int c) { return done(); }
    @Override protected ListenableFuture<?> handleReplaceMediaItems(int a, int b, List<MediaItem> l) { return done(); }
    @Override protected ListenableFuture<?> handleRemoveMediaItems(int a, int b) { return done(); }
    @Override protected ListenableFuture<?> handleRelease() {
        save(); stopCurrent(); h.removeCallbacksAndMessages(null);
        for (Deck d : decks) d.p.release();
        am.abandonAudioFocusRequest(focus);
        try { ctx.unregisterReceiver(noisy); } catch (Exception ignored) {}
        return done();
    }
}
