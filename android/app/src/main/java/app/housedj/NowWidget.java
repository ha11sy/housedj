package app.housedj;

import android.app.PendingIntent;
import android.appwidget.*;
import android.content.*;
import android.graphics.BitmapFactory;
import android.widget.RemoteViews;
import java.io.File;

public class NowWidget extends AppWidgetProvider {
    static final String PLAY = "app.housedj.PLAY", NEXT = "app.housedj.NEXT";

    @Override public void onUpdate(Context c, AppWidgetManager m, int[] ids) { paint(c); }

    @Override public void onReceive(Context c, Intent i) {
        String a = i.getAction();
        if (PLAY.equals(a) || NEXT.equals(a)) {
            Api.init(c);
            c.startService(new Intent(c, PlayerService.class));
            Engine e = PlayerService.engine;
            if (e != null) { if (NEXT.equals(a)) e.next(false); else if (e.playing) e.halt(); else e.resume(); }
            else PlayerService.onReady = () -> {
                Engine n = PlayerService.engine;
                if (n == null) return;
                if (NEXT.equals(a)) n.next(false); else n.resume();
            };
            paint(c);
            return;
        }
        super.onReceive(c, i);
    }

    static void paint(Context c) {
        Api.init(c);
        AppWidgetManager m = AppWidgetManager.getInstance(c);
        int[] ids = m.getAppWidgetIds(new ComponentName(c, NowWidget.class));
        if (ids.length == 0) return;
        Engine e = PlayerService.engine;
        org.json.JSONObject t = e != null && e.now() != null ? e.now().t : null;
        for (int id : ids) {
            RemoteViews v = new RemoteViews(c.getPackageName(), R.layout.widget);
            v.setTextViewText(R.id.w_title, t != null ? t.optString("title") : "HouseDJ");
            v.setTextViewText(R.id.w_artist, t != null ? t.optString("artist") : "Nothing playing");
            v.setTextViewText(R.id.w_play, e != null && e.playing ? "Pause" : "Play");
            File art = t != null ? Store.artFile(Api.artKey(t)) : null;
            if (art != null && art.exists()) v.setImageViewBitmap(R.id.w_art, BitmapFactory.decodeFile(art.getPath()));
            else v.setImageViewResource(R.id.w_art, R.drawable.ic_note);
            v.setOnClickPendingIntent(R.id.w_play, tap(c, PLAY, 1));
            v.setOnClickPendingIntent(R.id.w_next, tap(c, NEXT, 2));
            v.setOnClickPendingIntent(R.id.w_art, PendingIntent.getActivity(c, 3, new Intent(c, MainActivity.class), PendingIntent.FLAG_IMMUTABLE));
            m.updateAppWidget(id, v);
        }
    }

    static PendingIntent tap(Context c, String action, int req) {
        return PendingIntent.getBroadcast(c, req, new Intent(c, NowWidget.class).setAction(action), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }
}
