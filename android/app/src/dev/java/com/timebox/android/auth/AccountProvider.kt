package com.timebox.android.auth

import com.timebox.android.BuildConfig
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.Call
import okhttp3.HttpUrl.Companion.toHttpUrl

internal object AccountProvider {
    const val unavailable = "Could not verify this account. Check that scripts.dev_accounts is running on the emulator host."
    const val denied = "This test account does not have access to the local planner."
    private val origin = BuildConfig.DEFAULT_BASE_URL.toHttpUrl()

    fun configuredHttp(client: Call.Factory = accountAuthClient()): AccountAuthHttp {
        require(BuildConfig.DEBUG && BuildConfig.MULTI_USER && origin.host == "10.0.2.2" && origin.scheme == "http")
        require(BuildConfig.SUPABASE_PROJECT.isEmpty() && BuildConfig.SUPABASE_PUBLISHABLE_KEY.isEmpty())
        return AccountAuthHttp(origin, null, null, client)
    }

    enum class Profile(val id: String, val label: String, val description: String) {
        Alice("alice", "Alice", "Sample tasks and a planned block"),
        Bob("bob", "Bob", "A separate planner with one sample task"),
        NewUser("new", "New User", "Starts with an empty planner"),
    }

    fun signIn(auth: AccountAuth, profile: Profile) {
        auth.signInWith { http, calls, now ->
            require(http.planner == origin)
            http.token(calls, "dev", buildJsonObject { put("profile", profile.id) }, now)
        }
    }
}
