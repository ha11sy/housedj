package app.housedj;

import android.media.audiofx.Equalizer;
import java.util.*;
import org.json.*;

final class Eq {
    static final Map<Integer, Equalizer> fx = new HashMap<>();

    static JSONObject saved() { return Api.obj(Api.prefs().getString("eq", "{\"on\":false,\"preset\":0}")); }

    static synchronized void attach(int session) {
        if (session == 0) return;
        release(session);
        try {
            Equalizer e = new Equalizer(0, session);
            fx.put(session, e);
            apply(e);
        } catch (Exception ignored) {}
    }

    static synchronized void release(int session) {
        Equalizer e = fx.remove(session);
        if (e != null) try { e.release(); } catch (Exception ignored) {}
    }

    static synchronized void applyAll() { for (Equalizer e : fx.values()) apply(e); }

    static void apply(Equalizer e) {
        JSONObject s = saved();
        try {
            e.setEnabled(s.optBoolean("on"));
            if (!s.optBoolean("on")) return;
            int preset = s.optInt("preset", -1);
            if (preset >= 0 && preset < e.getNumberOfPresets()) e.usePreset((short) preset);
            JSONArray bands = s.optJSONArray("bands");
            if (bands != null) for (int i = 0; i < Math.min(bands.length(), e.getNumberOfBands()); i++)
                e.setBandLevel((short) i, (short) bands.optInt(i));
        } catch (Exception ignored) {}
    }

    static JSONObject describe() {
        JSONObject o = saved();
        Equalizer e = fx.isEmpty() ? null : fx.values().iterator().next();
        JSONArray presets = new JSONArray(), bands = new JSONArray();
        try {
            if (e == null) e = new Equalizer(0, 0);
            for (short i = 0; i < e.getNumberOfPresets(); i++) presets.put(e.getPresetName(i));
            short[] range = e.getBandLevelRange();
            Api.put(o, "min", range[0]); Api.put(o, "max", range[1]);
            for (short i = 0; i < e.getNumberOfBands(); i++)
                bands.put(Api.json("hz", e.getCenterFreq(i) / 1000, "level", e.getEnabled() ? e.getBandLevel(i) : 0));
            if (!fx.containsValue(e)) e.release();
        } catch (Exception ignored) {}
        Api.put(o, "presets", presets); Api.put(o, "bands", bands);
        return o;
    }
}
