package ir.mitra.app;
import android.Manifest;
import android.app.Activity;
import android.content.ComponentName;
import android.content.ContentUris;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ShortcutInfo;
import android.content.pm.ShortcutManager;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.drawable.Icon;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.MediaStore;
import android.view.WindowManager;
import android.webkit.*;
import android.content.res.ColorStateList;
import android.view.Gravity;
import android.view.View;
import android.widget.FrameLayout;
import android.widget.ProgressBar;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import org.json.JSONArray;
import org.json.JSONObject;

public class MainActivity extends Activity {
  private static final String[] ICONS = {"green", "blue", "orange", "gold", "black", "purple", "crimson", "ice", "rose"};
  private static final String MEDIA_HOST = "media.mitra.local";   // answered inside the app, never sent to the network
  private WebView web;
  private ValueCallback<Uri[]> files;

  class Bridge {
    @JavascriptInterface public void setIcon(String name) {
      boolean known = false;
      for (String n : ICONS) known |= n.equals(name);
      if (!known) return;
      PackageManager pm = getPackageManager();
      // switch the new one on first, so there is always one launcher icon
      pm.setComponentEnabledSetting(new ComponentName(MainActivity.this, "ir.mitra.app.Icon_" + name),
          PackageManager.COMPONENT_ENABLED_STATE_ENABLED, PackageManager.DONT_KILL_APP);
      for (String n : ICONS) if (!n.equals(name))
        pm.setComponentEnabledSetting(new ComponentName(MainActivity.this, "ir.mitra.app.Icon_" + n),
            PackageManager.COMPONENT_ENABLED_STATE_DISABLED, PackageManager.DONT_KILL_APP);
    }

    @JavascriptInterface public void shortcut(String title, String handle) {
      if (Build.VERSION.SDK_INT < 26 || handle == null || !handle.matches("\\w{3,32}")) return;
      ShortcutManager sm = getSystemService(ShortcutManager.class);
      Intent open = new Intent(MainActivity.this, MainActivity.class).setAction(Intent.ACTION_VIEW).putExtra("chat", handle);
      sm.requestPinShortcut(new ShortcutInfo.Builder(MainActivity.this, "chat_" + handle)
          .setShortLabel(title == null || title.isEmpty() ? handle : title)
          .setIcon(Icon.createWithResource(MainActivity.this, R.mipmap.ic_green)).setIntent(open).build(), null);
    }

    @JavascriptInterface public void askPermissions() { runOnUiThread(() -> ask()); }

    @JavascriptInterface public void setSecure(boolean on) {   // blocks screenshots and screen recording
      runOnUiThread(() -> {
        if (on) getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_SECURE);
      });
    }

    /** newest photos and videos, for the in-app picker */
    @JavascriptInterface public String gallery() {
      JSONArray out = new JSONArray();
      Uri table = MediaStore.Files.getContentUri("external");
      String[] cols = {"_id", "media_type", "mime_type", "_display_name"};
      try (Cursor c = getContentResolver().query(table, cols, "media_type IN (1,3)", null, "date_added DESC")) {
        while (c != null && c.moveToNext() && out.length() < 120) {
          long id = c.getLong(0);
          boolean video = c.getInt(1) == 3;
          String path = (video ? "v/" : "i/") + id;
          out.put(new JSONObject().put("video", video).put("type", c.getString(2)).put("name", c.getString(3))
              .put("url", "https://" + MEDIA_HOST + "/m/" + path).put("thumb", "https://" + MEDIA_HOST + "/t/" + path));
        }
      } catch (Exception ignored) { }
      return out.toString();
    }
  }

  private WebResourceResponse media(Uri u) {
    try {
      List<String> p = u.getPathSegments();
      boolean video = p.get(1).equals("v");
      long id = Long.parseLong(p.get(2));
      Uri item = ContentUris.withAppendedId(video ? MediaStore.Video.Media.EXTERNAL_CONTENT_URI : MediaStore.Images.Media.EXTERNAL_CONTENT_URI, id);
      InputStream in;
      String type;
      if (p.get(0).equals("t")) {
        Bitmap b = video
            ? MediaStore.Video.Thumbnails.getThumbnail(getContentResolver(), id, MediaStore.Video.Thumbnails.MINI_KIND, null)
            : MediaStore.Images.Thumbnails.getThumbnail(getContentResolver(), id, MediaStore.Images.Thumbnails.MINI_KIND, null);
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        b.compress(Bitmap.CompressFormat.JPEG, 70, bytes);
        in = new ByteArrayInputStream(bytes.toByteArray());
        type = "image/jpeg";
      } else {
        in = getContentResolver().openInputStream(item);
        type = getContentResolver().getType(item);
      }
      return new WebResourceResponse(type, null, 200, "OK", Collections.singletonMap("Access-Control-Allow-Origin", "*"), in);
    } catch (Exception e) {
      return new WebResourceResponse("text/plain", "utf-8", 404, "Not found", Collections.singletonMap("Access-Control-Allow-Origin", "*"), new ByteArrayInputStream(new byte[0]));
    }
  }

  private void ask() {
    List<String> want = new ArrayList<>();
    Collections.addAll(want, Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO,
        Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION);
    if (Build.VERSION.SDK_INT >= 33) Collections.addAll(want, "android.permission.READ_MEDIA_IMAGES",
        "android.permission.READ_MEDIA_VIDEO", "android.permission.READ_MEDIA_AUDIO", "android.permission.POST_NOTIFICATIONS");
    else want.add(Manifest.permission.READ_EXTERNAL_STORAGE);
    requestPermissions(want.toArray(new String[0]), 2);
  }

  private boolean own(Uri u) {
    if ("file".equals(u.getScheme())) return true;
    String host = BuildConfig.SERVER_URL.isEmpty() ? null : Uri.parse(BuildConfig.SERVER_URL).getHost();
    return host != null && host.equals(u.getHost());
  }

  private String start(Intent intent) {
    String url = BuildConfig.SERVER_URL;
    String base = url.isEmpty() ? "file:///android_asset/MITRA.html" : url;
    String chat = intent == null ? null : intent.getStringExtra("chat");
    return chat != null && chat.matches("\\w{3,32}") ? base + "#chat=" + chat : base;
  }

  @Override protected void onCreate(Bundle b) {
    super.onCreate(b);
    web = new WebView(this);
    web.setBackgroundColor(0);   // the opening picture shows through until the page has drawn
    FrameLayout root = new FrameLayout(this);
    root.addView(web, new FrameLayout.LayoutParams(-1, -1));
    final ProgressBar wait = new ProgressBar(this);
    wait.setIndeterminateTintList(ColorStateList.valueOf(0xFF2BD36A));
    FrameLayout.LayoutParams low = new FrameLayout.LayoutParams(-2, -2, Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL);
    low.bottomMargin = (int) (getResources().getDisplayMetrics().heightPixels * 0.13f);
    root.addView(wait, low);
    setContentView(root);
    WebSettings s = web.getSettings();
    s.setJavaScriptEnabled(true);
    s.setDomStorageEnabled(true);   // keeps the login between launches
    s.setDatabaseEnabled(true);
    s.setAllowFileAccess(true);
    s.setGeolocationEnabled(true);
    s.setMediaPlaybackRequiresUserGesture(false);
    web.addJavascriptInterface(new Bridge(), "Android");
    web.setWebViewClient(new WebViewClient() {
      @Override public void onPageCommitVisible(WebView v, String url) { wait.setVisibility(View.GONE); }
      @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
        Uri u = r.getUrl();
        if (own(u)) return false;
        try { startActivity(new Intent(Intent.ACTION_VIEW, u)); } catch (Exception ignored) { }
        return true;   // other sites never run inside the app
      }
      @Override public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r) {
        return MEDIA_HOST.equals(r.getUrl().getHost()) ? media(r.getUrl()) : null;
      }
    });
    web.setWebChromeClient(new WebChromeClient() {
      @Override public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams p) {
        if (files != null) files.onReceiveValue(null);
        files = cb;
        Intent pick = p.createIntent();
        pick.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, p.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE);
        try { startActivityForResult(pick, 1); }
        catch (Exception e) { files = null; return false; }
        return true;
      }
      @Override public void onPermissionRequest(PermissionRequest r) { r.grant(r.getResources()); }
      @Override public void onGeolocationPermissionsShowPrompt(String origin, GeolocationPermissions.Callback cb) {
        cb.invoke(origin, own(Uri.parse(origin)), false);
      }
    });
    ask();
    web.loadUrl(start(getIntent()));
  }

  @Override protected void onActivityResult(int req, int res, Intent data) {
    if (req == 1 && files != null) {
      Uri[] picked = WebChromeClient.FileChooserParams.parseResult(res, data);
      if (res == RESULT_OK && data != null && data.getClipData() != null) {
        picked = new Uri[data.getClipData().getItemCount()];
        for (int i = 0; i < picked.length; i++) picked[i] = data.getClipData().getItemAt(i).getUri();
      }
      files.onReceiveValue(picked);
      files = null;
    }
  }

  @Override protected void onPause() { super.onPause(); CookieManager.getInstance().flush(); }

  @Override public void onBackPressed() {
    if (web.canGoBack()) web.goBack(); else super.onBackPressed();
  }
}
