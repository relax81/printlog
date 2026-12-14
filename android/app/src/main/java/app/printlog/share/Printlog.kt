package app.printlog.share

import android.content.Context
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/**
 * The only contract between this app and printlog (versioned, see app/web.py "/api/share/v1"):
 *  GET  api/share/v1            -> {"share": 1, "version": "..."}   (connection test)
 *  GET  api/share/v1/extract.js -> JS expression, run in the loaded page; returns an object or null (= not ready yet)
 *  POST api/share/v1            -> form fields from that object (+ "text") -> {"open": "<path relative to the address>"}
 * Everything else (what to read from a page, what to do with it, which page to show) lives in printlog.
 */
object Printlog {
    private const val PREFS = "printlog"
    private const val KEY_BASE = "base"

    fun base(ctx: Context): String? =
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY_BASE, null)?.takeIf { it.isNotBlank() }

    fun saveBase(ctx: Context, base: String) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY_BASE, base).apply()
    }

    /** "printlog.example.org" -> "https://printlog.example.org/" (always ends with a slash). */
    fun normalize(input: String): String {
        var s = input.trim()
        if (s.isEmpty()) return s
        if (!s.startsWith("http://") && !s.startsWith("https://")) s = "https://$s"
        if (!s.endsWith("/")) s += "/"
        return s
    }

    fun resolve(base: String, path: String): String = URL(URL(base), path).toString()

    private fun open(url: String, method: String = "GET"): HttpURLConnection =
        (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = method
            connectTimeout = 10_000
            readTimeout = 60_000 // printlog may download the preview image before answering
            setRequestProperty("Accept", "application/json, application/javascript, */*")
        }

    private fun HttpURLConnection.body(): String {
        val code = responseCode
        val stream = if (code in 200..299) inputStream else (errorStream ?: throw java.io.IOException("HTTP $code"))
        val text = stream.bufferedReader().use { it.readText() }
        if (code !in 200..299) throw java.io.IOException("HTTP $code")
        return text
    }

    /** Connection test. Returns printlog's version label, throws if it is not a printlog with the share interface. */
    fun info(base: String): String {
        val j = JSONObject(open(resolve(base, "api/share/v1")).body())
        if (j.optInt("share", 0) < 1) throw IllegalStateException("no share interface")
        return j.optString("version", "")
    }

    fun extractScript(base: String): String = open(resolve(base, "api/share/v1/extract.js")).body()

    /** Sends the page data; returns the absolute URL printlog wants to show next. */
    fun send(base: String, fields: Map<String, String>): String {
        val form = fields.entries.joinToString("&") {
            URLEncoder.encode(it.key, "UTF-8") + "=" + URLEncoder.encode(it.value, "UTF-8")
        }.toByteArray(Charsets.UTF_8)
        val c = open(resolve(base, "api/share/v1"), "POST")
        c.doOutput = true
        c.setRequestProperty("Content-Type", "application/x-www-form-urlencoded; charset=utf-8")
        c.setFixedLengthStreamingMode(form.size)
        c.outputStream.use { it.write(form) }
        val j = JSONObject(c.body())
        return resolve(base, j.optString("open", "ideas"))
    }
}
