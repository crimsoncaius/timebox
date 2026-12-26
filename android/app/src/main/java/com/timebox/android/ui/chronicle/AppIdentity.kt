package com.timebox.android.ui.chronicle

import android.content.Context
import android.content.pm.PackageManager
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.core.graphics.drawable.toBitmap

internal data class AppIdentity(val label: String, val icon: ImageBitmap?)

/** Resolve on the IO dispatcher. Archived apps may be uninstalled or hidden by package visibility. */
@Suppress("DEPRECATION")
internal fun Context.appIdentity(packageName: String): AppIdentity = try {
    val info = packageManager.getApplicationInfo(packageName, 0)
    AppIdentity(
        info.loadLabel(packageManager).toString(),
        info.loadIcon(packageManager).toBitmap(96, 96).asImageBitmap(),
    )
} catch (_: PackageManager.NameNotFoundException) {
    AppIdentity(packageName, null)
} catch (_: SecurityException) {
    AppIdentity(packageName, null)
}
