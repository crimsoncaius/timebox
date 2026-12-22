package com.timebox.android.auth

import android.content.Context
import com.timebox.android.BuildConfig
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.IOException
import java.time.ZoneId
import java.util.UUID

internal sealed interface AccountAuthState {
    val lease: AccountLease? get() = null

    data class Checking(override val lease: AccountLease? = null) : AccountAuthState
    data class SignedOut(val message: String? = null) : AccountAuthState
    data object WaitingForBrowser : AccountAuthState
    data object PendingDeletion : AccountAuthState
    data class Retry(val message: String, override val lease: AccountLease?) : AccountAuthState
    data class Active(override val lease: AccountLease) : AccountAuthState
}

internal class AccountAuth(
    private val scope: CoroutineScope,
    private val store: AccountAuthStore,
    private val http: AccountAuthHttp,
    private val io: CoroutineDispatcher,
    private val main: CoroutineDispatcher,
    private val now: () -> Long,
    private val timezone: () -> String,
    private val onAccountDiscarded: (UUID) -> Unit = {},
) {
    constructor(context: Context, scope: CoroutineScope, onAccountDiscarded: (UUID) -> Unit = {}) : this(
        scope,
        KeystoreAccountAuthStore(context.applicationContext, BuildConfig.SUPABASE_PROJECT, BuildConfig.DEFAULT_BASE_URL),
        AccountProvider.configuredHttp(),
        Dispatchers.IO,
        Dispatchers.Main.immediate,
        System::currentTimeMillis,
        { ZoneId.systemDefault().id },
        onAccountDiscarded,
    )

    private class Run {
        val calls = AccountAuthCalls()
        var attempt: StoredAccountAuth.BrowserAttempt? = null
        var credential: StoredAccountAuth.Credential? = null
        var grant: AccountGrant? = null
        var lease: AccountLease? = null

        fun close() {
            lease?.close()
            calls.close()
            lease = null
            grant = null
            credential = null
            attempt = null
        }
    }

    private val lock = Any()
    private val mutableState = MutableStateFlow<AccountAuthState>(AccountAuthState.Checking())
    val state: StateFlow<AccountAuthState> = mutableState.asStateFlow()
    private val loaded = CompletableDeferred<Unit>()
    private var restoreStarted = false
    private var current = Run()

    fun restore() {
        val run = synchronized(lock) {
            if (restoreStarted) return
            restoreStarted = true
            current
        }
        scope.launch(io) {
            val found = try {
                synchronized(lock) { load(run) }
            } catch (_: IOException) {
                discard(run, AccountAuthFailure.UNAVAILABLE.text)
                false
            } finally {
                loaded.complete(Unit)
            }
            if (found) perform(run) { verify(run, reuseGrant = false) }
        }
    }

    fun retry() {
        val run = synchronized(lock) {
            if (state.value !is AccountAuthState.Retry) return
            mutableState.value = AccountAuthState.Checking(current.lease)
            current
        }
        scope.launch(io) { perform(run) { verify(run, reuseGrant = true) } }
    }

    fun signInWith(exchange: (AccountAuthHttp, AccountAuthCalls, () -> Long) -> AccountGrant) {
        val run = synchronized(lock) {
            if (state.value !is AccountAuthState.SignedOut) return
            mutableState.value = AccountAuthState.Checking()
            current
        }
        scope.launch(io) { perform(run) { admit(run, exchange(http, run.calls, now)) } }
    }

    fun beginSignIn(onUrl: (String) -> Unit) {
        val run = synchronized(lock) {
            if (state.value !is AccountAuthState.SignedOut && state.value != AccountAuthState.WaitingForBrowser) return
            mutableState.value = AccountAuthState.Checking()
            current
        }
        scope.launch(io) {
            val attempt = try {
                synchronized(lock) {
                    if (run !== current) return@launch
                    val pending = AccountSignIn.start(now())
                    store.write(pending)
                    run.attempt = pending
                    mutableState.value = AccountAuthState.WaitingForBrowser
                    pending
                }
            } catch (_: IOException) {
                discard(run, AccountAuthFailure.SIGN_IN_FAILED.text)
                return@launch
            }
            val url = http.authorize(attempt)
            withContext(main) {
                if (synchronized(lock) { run === current && run.attempt === attempt }) onUrl(url)
            }
        }
    }

    fun receiveCallback(rawUrl: String?) {
        if (rawUrl == null) return
        restore()
        val run = synchronized(lock) { current }
        scope.launch(io) {
            loaded.await()
            perform(run) {
                val (code, verifier) = synchronized(lock) {
                    if (run !== current || state.value != AccountAuthState.WaitingForBrowser) return@perform
                    val attempt = run.attempt ?: return@perform
                    when (val callback = AccountSignIn.receive(attempt, rawUrl, now())) {
                        AccountCallback.Ignored -> return@perform
                        AccountCallback.Expired -> {
                            discard(run, expiredMessage)
                            return@perform
                        }
                        AccountCallback.ProviderError -> throw AccountAuthException(AccountAuthFailure.SIGN_IN_FAILED)
                        is AccountCallback.Code -> {
                            run.attempt = null
                            mutableState.value = AccountAuthState.Checking()
                            store.clear()
                            callback.value to attempt.verifier
                        }
                    }
                }
                admit(run, http.exchange(run.calls, code, verifier, now))
            }
        }
    }

    fun browserUnavailable() {
        val run = synchronized(lock) {
            if (state.value != AccountAuthState.WaitingForBrowser) return
            mutableState.value = AccountAuthState.Checking()
            current
        }
        scope.launch(io) { discard(run, "No browser is available for Google sign-in.") }
    }

    fun recover() {
        val (run, grant) = synchronized(lock) {
            if (state.value != AccountAuthState.PendingDeletion) return
            mutableState.value = AccountAuthState.Checking()
            current to checkNotNull(current.grant)
        }
        scope.launch(io) {
            perform(run) {
                http.recover(run.calls, grant)
                admit(run, grant)
            }
        }
    }

    fun signOut() {
        val (clearing, token, accountId) = synchronized(lock) {
            val accessToken = current.grant?.bearer?.token
            val account = current.credential?.accountId
            current.close()
            val replacement = Run()
            current = replacement
            restoreStarted = true
            mutableState.value = AccountAuthState.Checking()
            Triple(replacement, accessToken, account)
        }
        scope.launch(io) {
            accountId?.let(onAccountDiscarded)
            discard(clearing, null)
            loaded.complete(Unit)
            if (token != null) {
                try {
                    http.signOut(token)
                } catch (_: IOException) {
                }
            }
        }
    }

    private fun load(run: Run): Boolean {
        if (run !== current) return false
        when (val saved = store.read()) {
            null -> mutableState.value = AccountAuthState.SignedOut()
            is StoredAccountAuth.BrowserAttempt -> {
                if (AccountSignIn.expired(saved, now())) {
                    discard(run, expiredMessage)
                } else {
                    run.attempt = saved
                    mutableState.value = AccountAuthState.WaitingForBrowser
                }
            }
            is StoredAccountAuth.Credential -> {
                run.credential = saved
                return true
            }
        }
        return false
    }

    private fun verify(run: Run, reuseGrant: Boolean) {
        val (remembered, reusable) = synchronized(lock) {
            ensureCurrent(run)
            val credential = checkNotNull(run.credential)
            credential to run.grant?.takeIf { reuseGrant && now() < it.bearer.expiresAt }
        }
        val grant = reusable ?: http.refresh(run.calls, remembered.refreshToken, now)
        admit(run, grant)
    }

    private fun admit(run: Run, grant: AccountGrant) {
        synchronized(lock) {
            ensureCurrent(run)
            val credential = StoredAccountAuth.Credential(grant.refreshToken, run.credential?.accountId?.toString())
            run.grant = grant
            run.credential = credential
            store.write(credential)
        }
        val (account, analytics) = http.admit(run.calls, grant, timezone())
        synchronized(lock) {
            ensureCurrent(run)
            val expected = run.credential?.accountId
            if (expected != null && expected != account) throw AccountAuthException(AccountAuthFailure.ACCOUNT_CHANGED)
            if (expected == null) {
                val credential = StoredAccountAuth.Credential(grant.refreshToken, account.toString())
                run.credential = credential
                store.write(credential)
            }
            val lease = run.lease
            if (lease != null) {
                lease.analytics = analytics
                lease.renew(grant.bearer)
                mutableState.value = AccountAuthState.Active(lease)
            } else {
                val admitted = AccountLease(account, http.planner, grant.bearer, now, ::refreshLease, ::denyLease)
                admitted.analytics = analytics
                run.lease = admitted
                mutableState.value = AccountAuthState.Active(admitted)
            }
        }
    }

    private fun denyLease(lease: AccountLease) {
        synchronized(lock) {
            if (current.lease === lease) discard(current, AccountAuthFailure.DENIED.text)
        }
    }

    private fun refreshLease(lease: AccountLease) {
        val run = synchronized(lock) {
            if (current.lease !== lease || !lease.active) throw closedAccountLease()
            current
        }
        val failure = perform(run) { verify(run, reuseGrant = false) }
        if (failure != null) throw AccountAuthException(failure)
    }

    private inline fun perform(run: Run, work: () -> Unit): AccountAuthFailure? = try {
        work()
        null
    } catch (error: IOException) {
        val failure = (error as? AccountAuthException)?.failure ?: AccountAuthFailure.UNAVAILABLE
        synchronized(lock) {
            if (run === current) {
                if (failure == AccountAuthFailure.PENDING_DELETION) {
                    run.lease?.close()
                    run.lease = null
                    run.credential?.accountId?.let(onAccountDiscarded)
                    mutableState.value = AccountAuthState.PendingDeletion
                } else if (failure.discard || run.credential == null) {
                    discard(run, failure.text)
                } else {
                    run.lease?.pause()
                    mutableState.value = AccountAuthState.Retry(failure.text, run.lease)
                }
            }
        }
        failure
    }

    private fun discard(run: Run, message: String?) {
        synchronized(lock) {
            if (run !== current) return
            val accountId = run.credential?.accountId
            run.close()
            accountId?.let(onAccountDiscarded)
            current = Run()
            val result = try {
                store.clear()
                message
            } catch (_: IOException) {
                "Could not clear saved sign-in."
            }
            mutableState.value = AccountAuthState.SignedOut(result)
        }
    }

    private fun ensureCurrent(run: Run) {
        if (run !== current) throw closedAccountLease()
    }

    private companion object {
        const val expiredMessage = "Google sign-in expired. Try again."
    }
}
