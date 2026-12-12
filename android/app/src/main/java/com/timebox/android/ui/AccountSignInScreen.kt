package com.timebox.android.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.timebox.android.auth.AccountAuth
import com.timebox.android.auth.AccountAuthState
import com.timebox.android.ui.components.PrimaryButton
import com.timebox.android.ui.theme.TimeboxTheme

@Composable
internal fun AccountSignInScreen(
    state: AccountAuthState,
    auth: AccountAuth,
    onSignIn: () -> Unit,
) {
    val colors = TimeboxTheme.colors
    val message = when (state) {
        is AccountAuthState.SignedOut -> state.message ?: signInPrompt
        is AccountAuthState.Retry -> state.message
        AccountAuthState.WaitingForBrowser -> "Finish signing in with Google in your browser."
        else -> "Checking your session…"
    }
    Box(Modifier.fillMaxSize().background(colors.bg).safeDrawingPadding().padding(24.dp), Alignment.Center) {
        Column(
            Modifier.widthIn(max = 360.dp).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(16.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Text(signInTitle, Modifier.semantics { heading() }, color = colors.on, style = TimeboxTheme.type.display)
            Text(message, Modifier.semantics { liveRegion = LiveRegionMode.Polite }, color = colors.onVariant,
                style = TimeboxTheme.type.body, textAlign = TextAlign.Center)
            when (state) {
                is AccountAuthState.SignedOut, AccountAuthState.WaitingForBrowser ->
                    SignInActions(auth, onSignIn)
                is AccountAuthState.Retry -> {
                    PrimaryButton("Retry", auth::retry, shape = RoundedCornerShape(12.dp))
                    TextButton(onClick = auth::signOut) { Text("Sign out", color = colors.on) }
                }
                else -> Unit
            }
        }
    }
}
