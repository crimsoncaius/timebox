package com.timebox.android.ui

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.layout.requiredWidth
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.res.colorResource
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.ExperimentalTextApi
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontVariation
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import com.timebox.android.R
import com.timebox.android.auth.AccountAuth
import com.timebox.android.auth.AccountAuthState
import com.timebox.android.ui.theme.TimeboxShapes
import com.timebox.android.ui.theme.TimeboxTheme

@OptIn(ExperimentalTextApi::class)
private val SignInHeadingFamily = FontFamily(
    Font(R.font.manrope_variable, FontWeight(350), variationSettings = FontVariation.Settings(FontVariation.weight(350))),
    Font(R.font.manrope_variable, FontWeight(650), variationSettings = FontVariation.Settings(FontVariation.weight(650))),
)

@Composable
internal fun AccountSignInScreen(
    state: AccountAuthState,
    auth: AccountAuth,
    onSignIn: () -> Unit,
) {
    val colors = TimeboxTheme.colors
    val background = if (colors.isDark) Color(0xFF121212) else colors.bg
    val message = when (state) {
        is AccountAuthState.SignedOut -> state.message ?: signInPrompt
        is AccountAuthState.Retry -> state.message
        AccountAuthState.WaitingForBrowser -> "Finish signing in with Google in your browser."
        AccountAuthState.PendingDeletion -> com.timebox.android.auth.AccountAuthFailure.PENDING_DELETION.text
        is AccountAuthState.Checking, is AccountAuthState.Active -> {
            // The verified planner can arrive one frame after the Active state.
            Box(Modifier.fillMaxSize().background(background), contentAlignment = Alignment.Center) {
                Text(
                    "Checking your session…",
                    Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                    color = colors.onVariant,
                    style = TimeboxTheme.type.body,
                )
            }
            return
        }
    }
    val topInsets = WindowInsets.safeDrawing.only(WindowInsetsSides.Top)
    BoxWithConstraints(
        Modifier.fillMaxSize().background(background)
            .windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Horizontal + WindowInsetsSides.Bottom)),
    ) {
        val shortLandscape = maxWidth >= 500.dp && maxHeight <= 500.dp
        val wide = maxWidth >= 640.dp || shortLandscape
        val compact = maxHeight <= 650.dp
        val formWidth = when {
            shortLandscape -> maxOf(320.dp, maxWidth * .5f)
            wide -> maxWidth * .45f
            else -> maxWidth
        }
        val artWidth = if (wide) maxWidth - formWidth else minOf(maxWidth + 52.dp, 550.dp)
        val headingSize = if (shortLandscape) (maxWidth.value / 20f).coerceIn(32f, 42f).sp
            else (maxWidth.value / 10f).coerceIn(34f, 46f).sp

        Layout(
            modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()),
            content = {
                SignInPlanner(artWidth, wide, topInsets)
                SignInForm(
                    state, auth, onSignIn, compact, headingSize, message,
                    modifier = if (wide) Modifier.windowInsetsPadding(topInsets) else Modifier,
                )
            },
        ) { measurables, constraints ->
            val (planner, login) = measurables
            val form = login.measure(Constraints.fixedWidth(formWidth.roundToPx()))
            val minArtHeight = if (compact) 246.dp else 272.dp
            val artHeight = if (wide) maxOf(constraints.minHeight, form.height)
                else maxOf(minArtHeight.roundToPx(), constraints.minHeight - form.height)
            val art = planner.measure(Constraints.fixed(
                width = if (wide) constraints.maxWidth - form.width else constraints.maxWidth,
                height = artHeight,
            ))
            layout(constraints.maxWidth, if (wide) art.height else art.height + form.height) {
                art.placeRelative(0, 0)
                if (wide) form.placeRelative(art.width, (art.height - form.height) / 2)
                else form.placeRelative(0, art.height)
            }
        }
    }
}

@Composable
private fun SignInPlanner(imageWidth: Dp, wide: Boolean, topInsets: WindowInsets) {
    val colors = TimeboxTheme.colors
    val field = if (colors.isDark) Color(0xFF211E1A) else Color(0xFFECE5D8)
    val line = if (colors.isDark) colors.outlineVariant else colors.highest
    val drawable = if (colors.isDark) R.drawable.sign_in_planner_dark else R.drawable.sign_in_planner
    Box(Modifier.fillMaxSize().background(field).clipToBounds(), contentAlignment = Alignment.Center) {
        Image(
            painter = painterResource(drawable),
            contentDescription = null,
            modifier = Modifier.matchParentSize().windowInsetsPadding(topInsets).requiredWidth(imageWidth),
            contentScale = ContentScale.Fit,
        )
        if (wide) VerticalDivider(Modifier.align(Alignment.CenterEnd), color = line)
        else HorizontalDivider(Modifier.align(Alignment.BottomCenter), color = line)
    }
}

@Composable
private fun SignInForm(
    state: AccountAuthState,
    auth: AccountAuth,
    onSignIn: () -> Unit,
    compact: Boolean,
    headingSize: TextUnit,
    message: String,
    modifier: Modifier = Modifier,
) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    val messageColor = when {
        state is AccountAuthState.Retry || state is AccountAuthState.SignedOut && state.message != null -> colors.error
        colors.isDark -> Color(0xFFB9B4B1)
        else -> colors.onVariant
    }
    Box(modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
        Column(
            Modifier.widthIn(max = 472.dp).fillMaxWidth().padding(
                start = 26.dp,
                top = if (compact) 21.dp else 26.dp,
                end = 26.dp,
                bottom = if (compact) 22.dp else 30.dp,
            ),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Box(
                    Modifier.size(29.dp)
                        .background(colorResource(R.color.timebox_launcher_background), RoundedCornerShape(8.dp)),
                    contentAlignment = Alignment.Center,
                ) {
                    Image(painterResource(R.drawable.ic_launcher_foreground), null, Modifier.requiredSize(38.dp))
                }
                Text(
                    signInBrand,
                    color = colors.on,
                    style = type.sectionTitle.copy(
                        fontFamily = SignInHeadingFamily, fontWeight = FontWeight(650), fontSize = 21.sp,
                        lineHeight = 1.2.em, letterSpacing = (-0.035).em,
                    ),
                )
            }
            Spacer(Modifier.height(18.dp))
            Text(
                "Open your day",
                Modifier.semantics { heading() },
                color = colors.on,
                style = type.screenTitle.copy(
                    fontFamily = SignInHeadingFamily, fontWeight = FontWeight(350), fontSize = headingSize,
                    lineHeight = 1.04.em, letterSpacing = (-0.04).em,
                ),
            )
            Spacer(Modifier.height(12.dp))
            Text(
                message,
                Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                color = messageColor,
                style = type.body.copy(fontSize = 15.sp, lineHeight = 22.5.sp),
            )
            when (state) {
                is AccountAuthState.SignedOut, AccountAuthState.WaitingForBrowser -> {
                    Spacer(Modifier.height(if (compact) 18.dp else 22.dp))
                    SignInActions(auth, onSignIn)
                }
                is AccountAuthState.Retry, AccountAuthState.PendingDeletion -> {
                    Spacer(Modifier.height(if (compact) 18.dp else 22.dp))
                    if (state == AccountAuthState.PendingDeletion) SignInButton("Recover account", auth::recover)
                    else SignInButton("Retry", auth::retry)
                    TextButton(
                        onClick = auth::signOut,
                        modifier = Modifier.padding(top = 8.dp),
                        contentPadding = PaddingValues(0.dp),
                    ) {
                        Text("Sign out", color = colors.on, style = type.body, textDecoration = TextDecoration.Underline)
                    }
                }
                else -> Unit
            }
        }
    }
}

@Composable
internal fun SignInButton(text: String, onClick: () -> Unit, leading: @Composable (() -> Unit)? = null) {
    val colors = TimeboxTheme.colors
    Button(
        onClick = onClick,
        modifier = Modifier.fillMaxWidth().heightIn(min = 54.dp),
        shape = TimeboxShapes.field,
        colors = ButtonDefaults.buttonColors(
            containerColor = colors.accent,
            contentColor = if (colors.isDark) Color(0xFF102442) else Color.White,
        ),
        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 10.dp),
    ) {
        if (leading != null) {
            leading()
            Spacer(Modifier.width(12.dp))
        }
        Text(
            text,
            style = TimeboxTheme.type.button.copy(fontSize = 15.sp, fontWeight = FontWeight.SemiBold, lineHeight = 21.sp),
            textAlign = TextAlign.Center,
        )
    }
}
