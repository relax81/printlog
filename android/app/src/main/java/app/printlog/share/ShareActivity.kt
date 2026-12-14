package app.printlog.share

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import org.json.JSONObject

/**
 * Share target. Loads the shared page invisibly in a WebView (a real browser engine, so pages that block server
 * requests still work), runs printlog's extract script in it, sends the result to printlog and opens the page
 * printlog answers with. If the page cannot be read in time, it sends the shared text/link alone (fallback).
 */
class ShareActivity : Activity() {
    companion object {
        const val EXTRA_PENDING = "pending_share"
        private const val POLL_MS = 700L
        private const val TIMEOUT_MS = 25_000L
        private val URL_RE = Regex("""https?://[^\s<>"']+""")
    }

    private val ui = Handler(Looper.getMainLooper())
    private lateinit var base: String
    private lateinit var shared: String
    private var script: String? = null
    private var web: WebView? = null
    private var done = false
    private var started = 0L

    private lateinit var status: TextView
    private lateinit var progress: ProgressBar
    private lateinit var linkOnly: Button
    private lateinit var second: Button

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        shared = listOfNotNull(intent.getStringExtra(Intent.EXTRA_TEXT), intent.getStringExtra(Intent.EXTRA_SUBJECT))
            .firstOrNull { it.isNotBlank() } ?: ""
        val b = Printlog.base(this)
        if (b == null) {
            startActivity(Intent(this, SettingsActivity::class.java).putExtra(EXTRA_PENDING, shared))
            finish()
            return
        }
        base = b
        buildUi()
        start()
    }

    private fun buildUi() {
        val pad = (20 * resources.displayMetrics.density).toInt()
        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(pad, pad, pad, pad) }
        status = TextView(this).apply { textSize = 16f }
        progress = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply { isIndeterminate = true }
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        linkOnly = Button(this).apply { text = getString(R.string.link_only); setOnClickListener { sendLinkOnly() } }
        second = Button(this).apply { text = getString(R.string.cancel); setOnClickListener { finish() } }
        row.addView(linkOnly)
        row.addView(second)
        col.addView(status)
        col.addView(progress)
        col.addView(row)
        setContentView(col)
        setFinishOnTouchOutside(false)
    }

    private fun showError(msg: String) {
        status.text = msg
        progress.visibility = View.GONE
        linkOnly.text = getString(R.string.retry)
        linkOnly.setOnClickListener { recreate() }
        second.text = getString(R.string.settings)
        second.setOnClickListener { startActivity(Intent(this, SettingsActivity::class.java)); finish() }
    }

    private fun start() {
        status.text = getString(R.string.reading)
        val link = URL_RE.find(shared)?.value?.trimEnd('.', ',', ';', ')')
        if (link == null) { // nothing to load: let printlog decide what to do with the text
            send(mapOf("text" to shared))
            return
        }
        Thread {
            try {
                val s = Printlog.extractScript(base)
                runOnUiThread { script = s; load(link) }
            } catch (e: Exception) {
                runOnUiThread { showError(getString(R.string.unreachable, e.message ?: e.javaClass.simpleName)) }
            }
        }.start()
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun load(link: String) {
        val w = WebView(this)
        w.settings.javaScriptEnabled = true
        w.settings.domStorageEnabled = true
        w.settings.blockNetworkImage = true // only the page data is needed, printlog fetches the preview itself
        w.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val scheme = request.url.scheme ?: ""
                return scheme != "http" && scheme != "https" // never leave to other apps (intent://, market:// …)
            }
            override fun onPageFinished(view: WebView, url: String) = poll()
        }
        // Invisible but attached, so the page renders and runs like in a browser tab.
        (window.decorView as ViewGroup).addView(w, 0, ViewGroup.LayoutParams(1, 1))
        w.alpha = 0f
        web = w
        started = System.currentTimeMillis()
        w.loadUrl(link)
        ui.postDelayed(::tick, POLL_MS)
    }

    private fun tick() {
        if (done) return
        if (System.currentTimeMillis() - started > TIMEOUT_MS) {
            sendLinkOnly()
            return
        }
        poll()
        ui.postDelayed(::tick, POLL_MS)
    }

    private fun poll() {
        val w = web ?: return
        val s = script ?: return
        if (done) return
        w.evaluateJavascript(s) { result ->
            if (done || result == null || result == "null" || !result.startsWith("{")) return@evaluateJavascript
            val j = try { JSONObject(result) } catch (e: Exception) { return@evaluateJavascript }
            val fields = mutableMapOf("text" to shared)
            j.keys().forEach { k -> fields[k] = j.opt(k)?.toString() ?: "" }
            send(fields)
        }
    }

    private fun sendLinkOnly() {
        if (done) return
        send(mapOf("text" to shared))
    }

    private fun send(fields: Map<String, String>) {
        done = true
        status.text = getString(R.string.sending)
        linkOnly.isEnabled = false
        Thread {
            try {
                val target = Printlog.send(base, fields)
                runOnUiThread {
                    startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(target)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    finish()
                }
            } catch (e: Exception) {
                runOnUiThread {
                    done = false
                    linkOnly.isEnabled = true
                    showError(getString(R.string.unreachable, e.message ?: e.javaClass.simpleName))
                }
            }
        }.start()
    }

    override fun onDestroy() {
        done = true
        ui.removeCallbacksAndMessages(null)
        web?.destroy()
        super.onDestroy()
    }
}
