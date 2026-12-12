package com.timebox.android.ui

import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.dp
import com.timebox.android.auth.AccountAuth
import com.timebox.android.ui.components.PrimaryButton

internal const val signInTitle = "Timebox"
internal const val signInPrompt = "Sign in to open your day."

@Composable
internal fun SignInActions(auth: AccountAuth, onSignIn: () -> Unit) {
    PrimaryButton("Sign in with Google", onSignIn, shape = RoundedCornerShape(12.dp))
}
