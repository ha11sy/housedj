package app.housedj;

import android.app.PendingIntent;
import android.content.Intent;
import android.os.Handler;
import android.os.Looper;
import androidx.media3.common.MediaItem;
import androidx.media3.session.*;
import com.google.common.collect.ImmutableList;
import com.google.common.util.concurrent.*;
import java.util.*;
import java.util.concurrent.Callable;
import org.json.JSONObject;

public class PlayerService extends MediaLibraryService {
    static Engine engine;
    static Runnable onReady;
    MediaLibrarySession session;
    final ListeningExecutorService io = MoreExecutors.listeningDecorator(Api.IO);
    final Handler main = new Handler(Looper.getMainLooper());
    boolean wasPlaying;
    volatile double handoffAfter = Double.POSITIVE_INFINITY;
    final Runnable watch = new Runnable() { public void run() {
        main.postDelayed(this, 2000);
        Engine e = engine;
        boolean on = e != null && e.playing && !e.guest;
        if (on && !wasPlaying) {
            handoffAfter = Double.POSITIVE_INFINITY;
            Api.IO.execute(() -> {
                double at = System.currentTimeMillis() / 1000.0;
                try { at = Api.get("/playback").optDouble("at", at); } catch (Exception ignored) {}
                handoffAfter = at;
            });
        }
        wasPlaying = on;
        String mine = Api.prefs().getString("device", "");
        if (!on || mine.isEmpty() || Api.cookie().isEmpty() || handoffAfter == Double.POSITIVE_INFINITY) return;
        final double since = handoffAfter;
        Api.IO.execute(() -> {
            try {
                JSONObject p = Api.get("/playback");
                String id = p.optString("id");
                if (p.optBoolean("playing") && !id.isEmpty() && !id.equals(mine) && p.optDouble("at") > since)
                    main.post(() -> { if (engine != null && engine.playing && !engine.guest) engine.halt(); });
            } catch (Exception ignored) {}
        });
    } };

    @Override public void onCreate() {
        super.onCreate();
        Api.init(this);
        main.post(watch);
        engine = new Engine(this);
        engine.listener = new Engine.Listener() {
            public void changed() { NowWidget.paint(PlayerService.this); if (MainActivity.ui != null) MainActivity.ui.changed(); }
            public void message(String m) { if (MainActivity.ui != null) MainActivity.ui.message(m); }
        };
        DefaultMediaNotificationProvider n = new DefaultMediaNotificationProvider.Builder(this).build();
        n.setSmallIcon(R.drawable.ic_note);
        setMediaNotificationProvider(n);
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        session = new MediaLibrarySession.Builder(this, engine, new Cb()).setSessionActivity(open).build();
        addSession(session);
        if (onReady != null) onReady.run();
    }
    @Override public MediaLibrarySession onGetSession(MediaSession.ControllerInfo c) { return session; }
    @Override public void onTaskRemoved(Intent i) { if (engine != null && !engine.playing) stopSelf(); }
    @Override public void onDestroy() {
        main.removeCallbacks(watch);
        if (session != null) { engine.listener = null; session.release(); engine.release(); engine = null; session = null; }
        super.onDestroy();
    }

    static LibraryResult<ImmutableList<MediaItem>> page(List<MediaItem> l, int page, int size, LibraryParams p) {
        long from = Math.min(l.size(), (long) page * size), to = Math.min(l.size(), from + size);
        return LibraryResult.ofItemList(l.subList((int) from, (int) to), p);
    }
    ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> bg(Callable<List<MediaItem>> c, int page, int size, LibraryParams p) {
        return io.submit(() -> {
            try { return page(c.call(), page, size, p); }
            catch (Exception e) { return LibraryResult.ofError("HTTP 401".equals(e.getMessage()) ? LibraryResult.RESULT_ERROR_SESSION_AUTHENTICATION_EXPIRED : LibraryResult.RESULT_ERROR_IO); }
        });
    }
    static MediaSession.MediaItemsWithStartPosition wrap(Catalog.Load l, long ms) {
        List<MediaItem> items = new ArrayList<>();
        for (int i = 0; i < l.tracks.size(); i++) items.add(Catalog.track(l.tracks.get(i), "q|" + i));
        return new MediaSession.MediaItemsWithStartPosition(items, l.index, ms);
    }

    final class Cb implements MediaLibrarySession.Callback {
        @Override public ListenableFuture<LibraryResult<MediaItem>> onGetLibraryRoot(MediaLibrarySession s, MediaSession.ControllerInfo c, LibraryParams p) {
            return Futures.immediateFuture(LibraryResult.ofItem(Catalog.folder("root", "HouseDJ", "", null, null), p));
        }
        @Override public ListenableFuture<LibraryResult<MediaItem>> onGetItem(MediaLibrarySession s, MediaSession.ControllerInfo c, String id) {
            MediaItem m = Catalog.seen.get(id);
            return Futures.immediateFuture(LibraryResult.ofItem(m != null ? m : Catalog.folder(id, "HouseDJ", "", null, null), null));
        }
        @Override public ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> onGetChildren(MediaLibrarySession s, MediaSession.ControllerInfo c, String id, int page, int size, LibraryParams p) {
            return bg(() -> Catalog.children(id), page, size, p);
        }
        @Override public ListenableFuture<LibraryResult<Void>> onSearch(MediaLibrarySession s, MediaSession.ControllerInfo c, String q, LibraryParams p) {
            io.execute(() -> {
                int n = 0;
                try { n = Catalog.load("search:" + q).tracks.size(); } catch (Exception ignored) {}
                final int count = n;
                main.post(() -> { if (session != null) session.notifySearchResultChanged(c, q, count, p); });
            });
            return Futures.immediateFuture(LibraryResult.ofVoid());
        }
        @Override public ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> onGetSearchResult(MediaLibrarySession s, MediaSession.ControllerInfo c, String q, int page, int size, LibraryParams p) {
            return bg(() -> Catalog.children("search:" + q), page, size, p);
        }
        @Override public ListenableFuture<MediaSession.MediaItemsWithStartPosition> onSetMediaItems(MediaSession s, MediaSession.ControllerInfo c, List<MediaItem> items, int i, long ms) {
            if (items.isEmpty()) return Futures.immediateFailedFuture(new IllegalArgumentException());
            ListenableFuture<Catalog.Load> f = io.submit(() -> Catalog.resolve(items.get(0)));
            return Futures.transform(f, l -> {
                if (l.tracks.isEmpty() || engine == null) throw new IllegalStateException("Nothing to play");
                engine.pending = l;
                return wrap(l, 0);
            }, main::post);
        }
        @Override public ListenableFuture<MediaSession.MediaItemsWithStartPosition> onPlaybackResumption(MediaSession s, MediaSession.ControllerInfo c) {
            if (engine == null || engine.now() == null) return Futures.immediateFailedFuture(new UnsupportedOperationException());
            Catalog.Load l = new Catalog.Load(); l.resume = true; l.index = engine.idx;
            for (Engine.Item it : engine.q) l.tracks.add(it.t);
            engine.pending = l;
            return Futures.immediateFuture(wrap(l, engine.pos()));
        }
    }
}
