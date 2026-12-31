package app.housedj;

import android.content.*;
import android.database.Cursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import java.io.*;

/** Lets Android Auto and the lock screen load artwork that needs our session cookie. */
public class ArtProvider extends ContentProvider {
    @Override public boolean onCreate() { Api.init(getContext()); return true; }
    @Override public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        String k = uri.getLastPathSegment();
        if (k == null || !k.matches("\\d{1,12}")) throw new FileNotFoundException();
        File f = Store.artFile(k);
        if (!f.exists()) {
            File d = new File(getContext().getCacheDir(), "art"); d.mkdirs();
            f = new File(d, k);
            if (!f.exists()) try {
                byte[] b = Api.bytes(Api.open("/art/" + k + "?size=400", null).getInputStream());
                File tmp = File.createTempFile("art", null, d);
                try (FileOutputStream o = new FileOutputStream(tmp)) { o.write(b); }
                tmp.renameTo(f);
            } catch (IOException e) { throw new FileNotFoundException(k); }
        }
        return ParcelFileDescriptor.open(f, ParcelFileDescriptor.MODE_READ_ONLY);
    }
    @Override public String getType(Uri u) { return "image/jpeg"; }
    @Override public Cursor query(Uri u, String[] p, String s, String[] a, String o) { return null; }
    @Override public Uri insert(Uri u, ContentValues v) { return null; }
    @Override public int delete(Uri u, String s, String[] a) { return 0; }
    @Override public int update(Uri u, ContentValues v, String s, String[] a) { return 0; }
}
