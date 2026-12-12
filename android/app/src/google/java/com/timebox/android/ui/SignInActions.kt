package com.timebox.android.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.dp
import com.timebox.android.R
import com.timebox.android.auth.AccountAuth

internal const val signInBrand = "Timebox"
internal const val signInPrompt = "Use the Google account invited to Timebox."

@Composable
internal fun SignInActions(auth: AccountAuth, onSignIn: () -> Unit) {
    SignInButton("Sign in with Google", onSignIn) {
        Image(
            painter = painterResource(R.drawable.ic_google_sign_in),
            contentDescription = null,
            modifier = Modifier.size(28.dp).background(Color.White, CircleShape).padding(5.dp),
        )
    }
}
