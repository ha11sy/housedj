package app.housedj;

import android.app.*;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import java.io.*;
import java.net.HttpURLConnection;
import java.util.*;
import org.json.JSONObject;

public class DownloadService extends Service {
    static volatile boolean running;
    static volatile String error = "";

    static void start(Context c) { if (!running) c.startForegroundService(new Intent(c, DownloadService.class)); }

    @Override public IBinder onBind(Intent i) { return null; }

    private Notification note(String text) {
        return new Notification.Builder(this, "downloads").setSmallIcon(R.drawable.ic_note)
                .setContentTitle("Downloading music").setContentText(text).setOngoing(true).setOnlyAlertOnce(true).build();
    }

    @Override public int onStartCommand(Intent i, int flags, int id) {
        Api.init(this);
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("downloads", "Downloads", NotificationManager.IMPORTANCE_LOW));
        if (Build.VERSION.SDK_INT >= 29) startForeground(7, note("Starting…"), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        else startForeground(7, note("Starting…"));
        if (running) return START_NOT_STICKY;
        running = true; error = "";
        new Thread(() -> {
            Set<String> failed = new HashSet<>(); int streak = 0;
            while (streak < 5) {
                if (Api.prefs().getBoolean("wifiOnly", true) && Api.metered()) { error = "Waiting for Wi-Fi."; break; }
                List<JSONObject> todo = Store.all(false);
                todo.removeIf(t -> failed.contains(t.optString("rating_key")));
                if (todo.isEmpty()) break;
                JSONObject t = todo.get(0); String k = t.optString("rating_key");
                nm.notify(7, note(todo.size() + " left · " + t.optString("title")));
                try {
                    String a = Api.artKey(t);
                    if (t.optBoolean("has_art") && !Store.artFile(a).exists())
                        try { fetch("/art/" + a + "?size=500", Store.artFile(a)); } catch (IOException ignored) {}
                    int br = Api.settings().optInt("download", 192);
                    JSONObject info = Api.get("/audio/" + k);
                    Api.write(Store.infoFile(k), info.toString());
                    int orig = info.optInt("bitrate");
                    if (br > 0 && info.optBoolean("direct") && orig > 0 && orig <= br) br = 0;
                    fetch("/stream/" + k + (br > 0 ? "?transcode=true&bitrate=" + br : ""), Store.file(k));
                    streak = 0;
                } catch (IOException e) { failed.add(k); streak++; }
            }
            if (!failed.isEmpty()) error = "Some songs couldn't be downloaded.";
            running = false;
            stopForeground(STOP_FOREGROUND_REMOVE); stopSelf();
        }).start();
        return START_NOT_STICKY;
    }

    private void fetch(String path, File to) throws IOException {
        File tmp = new File(to.getPath() + ".part");
        HttpURLConnection c = Api.open(path, null);
        try (InputStream in = c.getInputStream(); OutputStream out = new FileOutputStream(tmp)) { Api.copy(in, out); }
        finally { c.disconnect(); }
        long want = c.getContentLengthLong();
        if (tmp.length() == 0 || (want > 0 && tmp.length() < want) || !tmp.renameTo(to)) { tmp.delete(); throw new IOException("empty"); }
    }
}
