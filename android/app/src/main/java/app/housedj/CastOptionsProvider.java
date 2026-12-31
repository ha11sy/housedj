package app.housedj;

import android.content.Context;
import com.google.android.gms.cast.CastMediaControlIntent;
import com.google.android.gms.cast.framework.*;
import java.util.List;

public class CastOptionsProvider implements OptionsProvider {
    @Override public CastOptions getCastOptions(Context c) {
        return new CastOptions.Builder().setReceiverApplicationId(CastMediaControlIntent.DEFAULT_MEDIA_RECEIVER_APPLICATION_ID).build();
    }
    @Override public List<SessionProvider> getAdditionalSessionProviders(Context c) { return null; }
}
