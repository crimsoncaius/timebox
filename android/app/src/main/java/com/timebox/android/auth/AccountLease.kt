package com.timebox.android.auth

import okhttp3.Call
import okhttp3.HttpUrl
import okhttp3.Interceptor
import okhttp3.OkHttpClient
import okhttp3.Response
import java.io.IOException
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

internal class AccountLease(
    val accountId: UUID,
    private val origin: HttpUrl,
    initialBearer: AccountBearer,
    private val now: () -> Long,
    private val refresh: (AccountLease) -> Unit,
    private val denied: (AccountLease) -> Unit,
) {
    @Volatile var analytics = false
    private val bearer = AtomicReference<AccountBearer?>(initialBearer)
    private val refreshLock = ReentrantLock()
    @Volatile private var paused = false
    val active: Boolean get() = !paused && bearer.get() != null

    val client: OkHttpClient = accountHttpClient()
        .addInterceptor(::authenticate)
        .addNetworkInterceptor { chain ->
            verifyOrigin(chain.request().url)
            ensureActive(chain.call())
            chain.proceed(chain.request())
        }
        .build()

    fun close() {
        if (bearer.getAndSet(null) == null) return
        client.dispatcher.cancelAll()
        client.connectionPool.evictAll()
    }

    fun pause() {
        paused = true
        client.dispatcher.cancelAll()
    }

    fun renew(value: AccountBearer) {
        bearer.updateAndGet { current -> current?.let { value } }
        paused = false
    }

    private fun authenticate(chain: Interceptor.Chain): Response {
        val request = chain.request().newBuilder().removeHeader("X-API-Key")
            .header("X-Timebox-Platform", "android").build()
        val call = chain.call()
        verifyOrigin(request.url)
        val initial = getBearer(call)
        val response = chain.proceed(request.newBuilder().header("Authorization", "Bearer ${initial.token}").build())
        if (response.code != 401 || request.body?.isOneShot() == true || request.body?.isDuplex() == true) {
            return validate(call, response)
        }

        response.close()
        val replacement = getBearer(call, initial)
        val retried = chain.proceed(request.newBuilder().header("Authorization", "Bearer ${replacement.token}").build())
        return validate(call, retried)
    }

    private fun getBearer(call: Call, rejected: AccountBearer? = null): AccountBearer = refreshLock.withLock {
        ensureActive(call)
        val current = bearer.get() ?: throw closedAccountLease()
        if (current === rejected || now() >= current.expiresAt) refresh(this)
        ensureActive(call)
        bearer.get() ?: throw closedAccountLease()
    }

    private fun ensureActive(call: Call) {
        if (!active || call.isCanceled()) throw closedAccountLease()
    }

    private fun verifyOrigin(url: HttpUrl) {
        if (url.scheme != origin.scheme || url.host != origin.host || url.port != origin.port ||
            url.username.isNotEmpty() || url.password.isNotEmpty()
        ) throw IOException("The planner request is outside the Timebox server origin.")
    }

    private fun validate(call: Call, response: Response): Response {
        if (response.code == 401 || response.code == 403) denied(this)
        if (active && !call.isCanceled()) return response
        response.close()
        throw closedAccountLease()
    }
}
