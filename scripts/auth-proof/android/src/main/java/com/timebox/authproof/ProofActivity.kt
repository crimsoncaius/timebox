package com.timebox.authproof

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.SystemClock
import android.text.InputType
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.util.Base64

class ProofActivity : Activity() {
    private lateinit var projectRef: EditText
    private lateinit var publishableKey: EditText
    private lateinit var signIn: Button
    private lateinit var status: TextView
    private var pending: SignInAttempt? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val fields = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val padding = (24 * resources.displayMetrics.density).toInt()
            setPadding(padding, padding, padding, padding)
        }
        projectRef = EditText(this).apply {
            hint = "Test Supabase project ref"
            setSingleLine(true)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
        }
        publishableKey = EditText(this).apply {
            hint = "Supabase publishable key"
            setSingleLine(true)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
        }
        signIn = Button(this).apply {
            text = "Sign in with Google"
            setOnClickListener { startSignIn() }
        }
        status = TextView(this).apply {
            text = "Use a disposable Supabase project and Google test account."
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        listOf(projectRef, publishableKey, signIn, status).forEach { fields.addView(it) }
        setContentView(ScrollView(this).apply { addView(fields) })

        if (intent.action == Intent.ACTION_VIEW) status.text = "Start Google sign-in in this app."
        setIntent(Intent(Intent.ACTION_MAIN))
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        receiveIntent(intent)
    }

    private fun startSignIn() {
        val auth = try {
            SupabaseAuth(projectRef.text.toString().trim(), publishableKey.text.toString().trim())
        } catch (_: IllegalArgumentException) {
            status.text = "Enter the 20-character test project ref and its sb_publishable_ key."
            return
        }
        val attempt = SignInAttempt(auth, SystemClock.elapsedRealtime())
        pending = attempt
        status.text = "Complete Google sign-in in your browser."
        try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(attempt.authorizeUrl.toString())).apply {
                addCategory(Intent.CATEGORY_BROWSABLE)
            })
        } catch (_: ActivityNotFoundException) {
            pending = null
            status.text = "Install or enable a browser, then try again."
        }
    }

    private fun receiveIntent(intent: Intent) {
        if (intent.action != Intent.ACTION_VIEW || !signIn.isEnabled) return
        val attempt = pending ?: return
        when (val callback = attempt.receive(intent.dataString, SystemClock.elapsedRealtime())) {
            Callback.Ignored -> return
            Callback.Expired -> status.text = "Sign-in expired. Try again."
            Callback.ProviderError -> status.text = "Google sign-in was canceled or failed. Try again."
            is Callback.Code -> verify(attempt.auth, callback)
        }
        pending = null
    }

    private fun verify(auth: SupabaseAuth, code: Callback.Code) {
        signIn.isEnabled = false
        status.text = "Checking the Supabase session."
        Thread {
            val result = try {
                val identity = auth.verifySession(code)
                "Google identity verified\n" +
                    "Supabase user ${fingerprint(identity.supabaseUserId)}\n" +
                    "Google subject ${fingerprint(identity.googleSubject)}"
            } catch (failure: ProofFailure) {
                "${failure.message} Start Google sign-in again."
            }
            runOnUiThread {
                if (!isDestroyed) {
                    status.text = result
                    signIn.isEnabled = true
                }
            }
        }.start()
    }

    private fun fingerprint(value: String): String =
        Base64.getUrlEncoder().withoutPadding().encodeToString(sha256(value)).take(12)
}
