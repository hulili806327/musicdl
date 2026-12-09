package com.musicdl.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Bundle;
import android.os.Environment;
import android.text.InputType;
import android.view.Menu;
import android.view.MenuItem;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

/**
 * MusicDL 安卓端：一个 WebView 壳，连到电脑上跑的 MusicDL 后台服务。
 * 首次打开会让用户填服务器地址（例如 http://192.168.1.10:5555）。
 */
public class MainActivity extends Activity {

    private static final String PREF = "musicdl";
    private static final String KEY_URL = "server_url";

    private WebView webView;
    private ProgressBar bar;
    private String serverUrl;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);

        bar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        bar.setMax(100);
        bar.setVisibility(View.GONE);

        webView = new WebView(this);
        root.addView(bar, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(3)));
        root.addView(webView, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        setContentView(root);

        setupWebView();

        serverUrl = prefs().getString(KEY_URL, "");
        if (serverUrl == null || serverUrl.trim().isEmpty()) {
            showSettingsDialog(true);
        } else {
            loadServer();
        }
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density);
    }

    private SharedPreferences prefs() {
        return getSharedPreferences(PREF, Context.MODE_PRIVATE);
    }

    private void setupWebView() {
        WebSettings s = webView.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        s.setBuiltInZoomControls(true);
        s.setDisplayZoomControls(false);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);

        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(webView, true);

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView view, int newProgress) {
                if (newProgress >= 100) {
                    bar.setVisibility(View.GONE);
                } else {
                    bar.setVisibility(View.VISIBLE);
                    bar.setProgress(newProgress);
                }
            }
        });

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public void onReceivedError(WebView view, int errorCode, String description, String failingUrl) {
                if (failingUrl != null && failingUrl.equals(serverUrl)) {
                    showOfflinePage(description);
                }
            }
        });

        webView.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String userAgent, String contentDisposition,
                                        String mimeType, long contentLength) {
                try {
                    String fileName = android.webkit.URLUtil.guessFileName(url, contentDisposition, mimeType);
                    DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
                    req.setMimeType(mimeType);
                    req.setTitle(fileName);
                    req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                    req.setDestinationInExternalPublicDir(Environment.DIRECTORY_MUSIC, "musicdl/" + fileName);
                    String cookie = CookieManager.getInstance().getCookie(url);
                    if (cookie != null) {
                        req.addRequestHeader("Cookie", cookie);
                    }
                    req.addRequestHeader("User-Agent", userAgent);
                    DownloadManager dm = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
                    if (dm != null) {
                        dm.enqueue(req);
                        toast("已开始下载：" + fileName);
                        return;
                    }
                } catch (Exception e) {
                    // 落到系统浏览器兜底
                }
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                } catch (Exception ignored) {
                }
            }
        });
    }

    private void toast(String msg) {
        android.widget.Toast.makeText(this, msg, android.widget.Toast.LENGTH_SHORT).show();
    }

    private void loadServer() {
        bar.setVisibility(View.VISIBLE);
        webView.loadUrl(serverUrl);
    }

    private void showOfflinePage(String reason) {
        String html = "<html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
                + "<style>body{font-family:sans-serif;background:#0f172a;color:#e2e8f0;padding:24px;line-height:1.7}"
                + "h2{color:#60a5fa}code{background:#1e293b;padding:2px 6px;border-radius:4px}"
                + "a{color:#60a5fa}</style></head><body>"
                + "<h2>连不上后台服务</h2>"
                + "<p>当前地址：<code>" + serverUrl + "</code></p>"
                + "<p>原因：<code>" + reason + "</code></p>"
                + "<p>请检查：</p>"
                + "<ol>"
                + "<li>电脑上已运行 <b>MusicDL Server</b>（窗口里会显示访问地址）</li>"
                + "<li>手机和电脑连的是<b>同一个 WiFi</b></li>"
                + "<li>电脑防火墙允许了 5555 端口</li>"
                + "<li>地址格式：<code>http://192.168.x.x:5555</code></li>"
                + "</ol>"
                + "<p>点右上角 <b>⋮ → 设置服务器地址</b> 可重新填写。</p>"
                + "</body></html>";
        webView.loadDataWithBaseURL(null, html, "text/html", "utf-8", null);
        bar.setVisibility(View.GONE);
    }

    private void showSettingsDialog(boolean firstTime) {
        final EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_TEXT_VARIATION_URI);
        input.setHint("http://192.168.1.10:5555");
        input.setText(serverUrl == null ? "http://192.168.1.10:5555" : serverUrl);

        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(20), dp(8), dp(20), 0);
        TextView tip = new TextView(this);
        tip.setText("填电脑上 MusicDL Server 显示的地址");
        tip.setTextSize(12);
        box.addView(tip);
        box.addView(input);

        AlertDialog.Builder b = new AlertDialog.Builder(this)
                .setTitle(firstTime ? "设置后台地址" : "服务器地址")
                .setView(box)
                .setCancelable(!firstTime)
                .setPositiveButton("连接", null)
                .setNegativeButton(firstTime ? "退出" : "取消", (d, w) -> {
                    if (firstTime) finish();
                });
        final AlertDialog dialog = b.create();
        dialog.show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String url = input.getText().toString().trim();
            if (!url.startsWith("http://") && !url.startsWith("https://")) {
                url = "http://" + url;
            }
            if (url.length() < 12) {
                toast("地址不完整");
                return;
            }
            if (url.endsWith("/")) {
                url = url.substring(0, url.length() - 1);
            }
            serverUrl = url;
            prefs().edit().putString(KEY_URL, url).apply();
            dialog.dismiss();
            loadServer();
        });
    }

    @Override
    public boolean onCreateOptionsMenu(Menu menu) {
        menu.add(0, 1, 0, "设置服务器地址");
        menu.add(0, 2, 1, "刷新");
        menu.add(0, 3, 2, "用浏览器打开");
        return true;
    }

    @Override
    public boolean onOptionsItemSelected(MenuItem item) {
        switch (item.getItemId()) {
            case 1:
                showSettingsDialog(false);
                return true;
            case 2:
                loadServer();
                return true;
            case 3:
                if (serverUrl != null) {
                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(serverUrl)));
                }
                return true;
            default:
                return super.onOptionsItemSelected(item);
        }
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            webView.loadUrl("about:blank");
            webView.destroy();
        }
        super.onDestroy();
    }
}
