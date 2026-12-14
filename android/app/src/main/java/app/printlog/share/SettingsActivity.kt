package app.printlog.share

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.text.InputType
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/** Launcher screen: set the printlog address once and test it. */
class SettingsActivity : Activity() {
    private lateinit var address: EditText
    private lateinit var status: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        title = getString(R.string.settings_title)
        val pad = (20 * resources.displayMetrics.density).toInt()
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        col.addView(TextView(this).apply { text = getString(R.string.settings_intro); textSize = 16f })
        address = EditText(this).apply {
            hint = "https://printlog.example.org"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            imeOptions = EditorInfo.IME_ACTION_DONE
            setSingleLine()
            setText(Printlog.base(this@SettingsActivity) ?: "")
            setOnEditorActionListener { _, _, _ -> saveAndTest(); true }
        }
        col.addView(address)
        col.addView(Button(this).apply { text = getString(R.string.save_test); setOnClickListener { saveAndTest() } })
        status = TextView(this).apply { textSize = 15f; setPadding(0, pad / 2, 0, pad / 2) }
        col.addView(status)
        col.addView(Button(this).apply {
            text = getString(R.string.open_printlog)
            setOnClickListener {
                Printlog.base(this@SettingsActivity)?.let { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(it))) }
            }
        })
        setContentView(ScrollView(this).apply { addView(col) })
        if (intent.getStringExtra(ShareActivity.EXTRA_PENDING) != null) status.text = getString(R.string.no_address)
    }

    private fun saveAndTest() {
        val base = Printlog.normalize(address.text.toString())
        if (base.isEmpty()) return
        address.setText(base)
        Printlog.saveBase(this, base)
        status.text = getString(R.string.testing)
        Thread {
            val msg = try {
                val v = Printlog.info(base)
                getString(R.string.connected, v) to true
            } catch (e: IllegalStateException) {
                getString(R.string.not_printlog) to false
            } catch (e: Exception) {
                getString(R.string.unreachable, e.message ?: e.javaClass.simpleName) to false
            }
            runOnUiThread {
                status.text = msg.first
                val pending = intent.getStringExtra(ShareActivity.EXTRA_PENDING)
                if (msg.second && pending != null) {
                    // Came here from a share without an address: continue that share now.
                    startActivity(Intent(this, ShareActivity::class.java).apply {
                        action = Intent.ACTION_SEND
                        type = "text/plain"
                        putExtra(Intent.EXTRA_TEXT, pending)
                    })
                    finish()
                }
            }
        }.start()
    }
}
