package com.timebox.android.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.ChevronRight
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import com.timebox.android.auth.AccountAuth
import com.timebox.android.auth.AccountProvider
import com.timebox.android.ui.theme.TimeboxTheme

internal const val signInBrand = "Timebox Dev"
internal const val signInPrompt = "Choose a local test account."

@Composable
internal fun SignInActions(auth: AccountAuth, onSignIn: () -> Unit) {
    val colors = TimeboxTheme.colors
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp)).background(colors.card)) {
        AccountProvider.Profile.entries.forEachIndexed { index, profile ->
            if (index > 0) HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = colors.hairline)
            Row(
                Modifier.fillMaxWidth().clickable(role = Role.Button) { AccountProvider.signIn(auth, profile) }
                    .padding(16.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text("Continue as ${profile.label}", color = colors.on, style = TimeboxTheme.type.sectionTitle)
                    Text(profile.description, color = colors.onVariant, style = TimeboxTheme.type.bodySmall)
                }
                Icon(Icons.Outlined.ChevronRight, contentDescription = null, tint = colors.accent)
            }
        }
    }
    Text(
        "Restarting the local server resets all test data.",
        Modifier.padding(top = 16.dp),
        color = colors.onVariant,
        style = TimeboxTheme.type.bodySmall,
    )
}
