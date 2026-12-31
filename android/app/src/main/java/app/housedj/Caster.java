package app.housedj;

import android.app.AlertDialog;
import androidx.mediarouter.media.*;
import com.google.android.gms.cast.*;
import com.google.android.gms.cast.framework.media.RemoteMediaClient;
import com.google.android.gms.cast.framework.*;
import com.google.android.gms.common.images.WebImage;
import android.net.Uri;
import java.util.*;
import org.json.JSONObject;

final class Caster {
    final MainActivity a;
    CastSession session;
    String token = "", device = "";
    boolean syncing, watching;
    long pos;
    boolean playing;
    final MediaRouter router;
    final MediaRouter.Callback scan = new MediaRouter.Callback() {};
    final RemoteMediaClient.Callback watch = new RemoteMediaClient.Callback() {
        @Override public void onStatusUpdated() { sync(); }
    };

    Caster(MainActivity a) {
        this.a = a;
        router = MediaRouter.getInstance(a);
        CastContext ctx = CastContext.getSharedInstance(a);
        ctx.addCastStateListener(state -> {});
        ctx.getSessionManager().addSessionManagerListener(new SessionManagerListener<Session>() {
            void set(Session s) {
                session = s instanceof CastSession ? (CastSession) s : null;
                device = session != null && session.getCastDevice() != null ? session.getCastDevice().getFriendlyName() : "";
                if (session != null) playCurrent();
            }
            public void onSessionStarted(Session s, String id) { set(s); }
            public void onSessionResumed(Session s, boolean w) { set(s); }
            public void onSessionEnded(Session s, int e) { session = null; device = ""; playing = false; watching = false; a.changed(); }
            public void onSessionStarting(Session s) {}
            public void onSessionStartFailed(Session s, int e) {
                a.message(e == 7 || e == 15 ? "The speaker didn't answer. Check it is on this Wi-Fi." : "Couldn't start casting.");
            }
            public void onSessionEnding(Session s) {}
            public void onSessionResuming(Session s, String id) {}
            public void onSessionResumeFailed(Session s, int e) {}
            public void onSessionSuspended(Session s, int r) {}
        }, Session.class);
    }

    boolean live() { return session != null && session.getRemoteMediaClient() != null; }
    String name() { return device == null ? "" : device; }

    void pick() {
        router.addCallback(new MediaRouteSelector.Builder().addControlCategory(CastMediaControlIntent.categoryForCast(CastMediaControlIntent.DEFAULT_MEDIA_RECEIVER_APPLICATION_ID)).build(),
                scan, MediaRouter.CALLBACK_FLAG_REQUEST_DISCOVERY);
        List<MediaRouter.RouteInfo> routes = new ArrayList<>();
        for (MediaRouter.RouteInfo r : router.getRoutes())
            if (r.isEnabled() && !r.isDefault() && r.supportsControlCategory(CastMediaControlIntent.categoryForCast(CastMediaControlIntent.DEFAULT_MEDIA_RECEIVER_APPLICATION_ID))) routes.add(r);
        if (session != null) {
            new AlertDialog.Builder(a).setTitle("Casting").setItems(new String[]{"Play here", "Stop casting"}, (d, w) -> {
                if (w == 1) leave(false);
                else leave(true);
            }).show();
            return;
        }
        if (routes.isEmpty()) { a.message("No Chromecast found on this Wi-Fi."); return; }
        String[] names = new String[routes.size()];
        for (int i = 0; i < names.length; i++) names[i] = routes.get(i).getName();
        new AlertDialog.Builder(a).setTitle("Cast to").setItems(names, (d, w) -> router.selectRoute(routes.get(w))).show();
    }

    void playCurrent() {
        Engine e = PlayerService.engine;
        if (session == null || e == null || e.now() == null) return;
        e.silence();
        a.syncCookie();
        Api.IO.execute(() -> {
            try { token = Api.post("/cast/token", new JSONObject()).optString("token"); }
            catch (Exception ex) { a.h.post(() -> a.message("Couldn't hand the song to the speaker.")); return; }
            List<MediaQueueItem> items = new ArrayList<>();
            int start = Math.max(0, e.idx);
            try {
                for (int i = start; i < e.q.size() && items.size() < 25; i++) items.add(item(e.q.get(i), i));
            } catch (Exception ex) { a.h.post(() -> a.message("Couldn't hand the song to the speaker.")); return; }
            a.h.post(() -> load(items, e.pos()));
        });
    }

    MediaQueueItem item(Engine.Item it, int i) throws Exception {
        JSONObject t = it.t;
        String type = "audio/mpeg";
        try { type = Api.get("/cast/info/" + t.optString("rating_key") + "?t=" + token).optString("type", type); } catch (Exception ignored) {}
        MediaMetadata m = new MediaMetadata(MediaMetadata.MEDIA_TYPE_MUSIC_TRACK);
        m.putString(MediaMetadata.KEY_TITLE, t.optString("title"));
        m.putString(MediaMetadata.KEY_ARTIST, t.optString("artist"));
        m.putString(MediaMetadata.KEY_ALBUM_TITLE, t.optString("album"));
        if (t.optBoolean("has_art")) m.addImage(new WebImage(Uri.parse(Api.server() + "/api/cast/art/" + Api.artKey(t) + "?t=" + token)));
        MediaInfo info = new MediaInfo.Builder(Api.server() + "/api/cast/stream/" + t.optString("rating_key") + "?t=" + token)
                .setStreamType(MediaInfo.STREAM_TYPE_BUFFERED).setContentType(type).setMetadata(m)
                .setStreamDuration(t.optLong("duration")).build();
        return new MediaQueueItem.Builder(info).setAutoplay(true).setCustomData(Api.json("i", i, "key", t.optString("rating_key"))).build();
    }

    void load(List<MediaQueueItem> items, long at) {
        RemoteMediaClient r = session == null ? null : session.getRemoteMediaClient();
        if (r == null || items.isEmpty()) return;
        if (!watching) { r.registerCallback(watch); watching = true; }
        r.queueLoad(items.toArray(new MediaQueueItem[0]), 0, MediaStatus.REPEAT_MODE_REPEAT_OFF, at, null)
                .setResultCallback(result -> { if (!result.getStatus().isSuccess()) a.message("The speaker couldn't play that song."); });
    }

    void sync() {
        RemoteMediaClient r = session == null ? null : session.getRemoteMediaClient();
        Engine e = PlayerService.engine;
        if (r == null || e == null) return;
        MediaStatus s = r.getMediaStatus();
        playing = r.isPlaying();
        pos = r.getApproximateStreamPosition();
        MediaQueueItem cur = r.getCurrentItem();
        JSONObject data = cur == null ? null : cur.getCustomData();
        int i = data == null ? -1 : data.optInt("i", -1);
        if (i >= 0 && i != e.idx) {
            syncing = true;
            e.pointAt(i);
            syncing = false;
        }
        if (s != null && s.getPlayerState() == MediaStatus.PLAYER_STATE_IDLE && s.getIdleReason() == MediaStatus.IDLE_REASON_FINISHED) {
            playing = false;
        }
        a.changed();
    }

    void play() { RemoteMediaClient r = client(); if (r != null) r.play(); }
    void pause() { RemoteMediaClient r = client(); if (r != null) r.pause(); }
    void seek(long ms) { RemoteMediaClient r = client(); if (r != null) r.seek(ms); }
    void next() { RemoteMediaClient r = client(); if (r != null) r.queueNext(null); }
    void prev() { RemoteMediaClient r = client(); if (r != null) r.queuePrev(null); }
    RemoteMediaClient client() { return session == null ? null : session.getRemoteMediaClient(); }

    void leave(boolean resume) {
        Engine e = PlayerService.engine;
        long at = pos;
        CastContext.getSharedInstance(a).getSessionManager().endCurrentSession(true);
        session = null; playing = false; device = "";
        if (resume && e != null && e.now() != null) e.playAt(e.idx, at, true, 0);
        else if (e != null) e.silence();
        a.changed();
    }

    void paint(JSONObject st) {
        if (!live()) return;
        Api.put(st, "playing", playing);
        Api.put(st, "moving", playing);
        Api.put(st, "pos", pos / 1000.0);
        Api.put(st, "active", true);
    }
}
