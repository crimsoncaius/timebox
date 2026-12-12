package com.timebox.android.auth

import com.timebox.android.BuildConfig
import okhttp3.HttpUrl.Companion.toHttpUrl

internal object AccountProvider {
    const val unavailable = "Could not verify your sign-in. Check your connection and try again."
    const val denied = "This Google account does not have access to Timebox."

    fun configuredHttp(): AccountAuthHttp {
        require(BuildConfig.MULTI_USER)
        val planner = BuildConfig.DEFAULT_BASE_URL.toHttpUrl()
        require(planner.isHttps || planner.toString() == "http://10.0.2.2:18053/")
        return AccountAuthHttp(planner, BuildConfig.SUPABASE_PROJECT, BuildConfig.SUPABASE_PUBLISHABLE_KEY)
    }
}
