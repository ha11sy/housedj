package app.housedj;

import static org.junit.Assert.*;
import static org.robolectric.Shadows.shadowOf;
import android.os.Looper;
import androidx.media3.common.*;
import androidx.media3.session.*;
import com.google.common.util.concurrent.ListenableFuture;
import java.io.FileOutputStream;
import java.time.Duration;
import java.util.*;
import org.json.*;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.*;
import org.robolectric.annotation.Config;

@RunWith(RobolectricTestRunner.class) @Config(sdk = 34)
public class EngineTest {
    static void idle(int ms) { for (int i = 0; i < ms; i += 50) { shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(50)); try { Thread.sleep(5); } catch (Exception e) {} } }
    static <T> T await(ListenableFuture<T> f) throws Exception { for (int i = 0; i < 200 && !f.isDone(); i++) idle(50); return f.get(); }
    static JSONArray tracks(int n) { JSONArray a = new JSONArray(); for (int i = 1; i <= n; i++) a.put(Api.json("rating_key", "" + i, "title", "T" + i, "artist", "A", "duration", 200000)); return a; }

    @Test public void flow() throws Exception {
        Api.init(RuntimeEnvironment.getApplication());
        Api.prefs().edit().putString("server", "http://127.0.0.1:9").commit();
        PlayerService s = Robolectric.buildService(PlayerService.class).create().get();
        Engine e = PlayerService.engine;
        assertEquals(Player.STATE_IDLE, e.getPlaybackState());
        java.nio.ByteBuffer w = java.nio.ByteBuffer.allocate(44 + 16000 * 20).order(java.nio.ByteOrder.LITTLE_ENDIAN);
        w.put("RIFF".getBytes()).putInt(w.capacity() - 8).put("WAVEfmt ".getBytes()).putInt(16).putShort((short) 1).putShort((short) 1).putInt(8000).putInt(16000).putShort((short) 2).putShort((short) 16).put("data".getBytes()).putInt(w.capacity() - 44);
        for (int i = 1; i <= 6; i++) java.nio.file.Files.write(Store.file("" + i).toPath(), w.array());
        e.setQueue(Engine.items(tracks(6)), "src", "#/x", null, false);
        e.playAt(0, 0, true, 0);
        assertEquals(6, e.getMediaItemCount()); assertTrue(e.getPlayWhenReady());
        for (int i = 0; i < 100 && !e.cur.p.isPlaying(); i++) idle(50);
        assertTrue("playing", e.cur.p.isPlaying());
        e.seekToNext(); assertEquals(1, e.idx); assertNotNull(e.fadeOld);
        e.seekTo(5000); assertNull(e.fadeOld); assertTrue(Math.abs(e.pos() - 5000) < 500);
        e.setShuffleModeEnabled(true); assertTrue(e.getShuffleModeEnabled());
        e.setShuffleModeEnabled(false); assertEquals("3", e.q.get(2).key());
        e.pause(); assertFalse(e.playing);
        e.play(); assertTrue(e.playing);
        e.playAt(5, 0, true, 0); e.ended(); assertFalse(e.playing); assertEquals(5, e.getCurrentMediaItemIndex());
        e.setRepeatMode(Player.REPEAT_MODE_ALL); e.next(false); assertEquals(0, e.idx);
        for (int i = 0; i < 100 && !e.cur.p.isPlaying(); i++) idle(50);
        e.seek(15000); for (int i = 0; i < 100 && e.idx == 0; i++) idle(50);
        assertEquals("auto crossfade", 1, e.idx);
        e.clearAll(); assertEquals(0, e.getMediaItemCount());
        Store.remove("none", null);

        Store.add("g1", "Group", tracks(3));
        for (int i = 1; i <= 3; i++) java.nio.file.Files.write(Store.file("" + i).toPath(), w.array());
        assertEquals(3, Store.all(true).size());
        MediaBrowser b = await(new MediaBrowser.Builder(s, s.session.getToken()).buildAsync());
        List<MediaItem> root = await(b.getChildren("root", 0, 50, null)).value;
        assertEquals("downloads", root.get(0).mediaId);
        List<MediaItem> kids = await(b.getChildren("dl:g1", 0, 50, null)).value;
        assertEquals(4, kids.size());
        b.setMediaItem(kids.get(2)); b.prepare(); b.play();
        for (int i = 0; i < 40 && !e.playing; i++) idle(50);
        assertEquals(1, e.idx); assertTrue(e.playing); assertEquals("Group", e.source);
        Store.remove(null, "1"); assertEquals(2, Store.tracks("g1").size());
        Store.remove("g1", null); assertEquals(0, Store.all(true).size());
        b.release(); s.onDestroy();
    }
}
