const statusNode = document.querySelector('#status')
const signIn = document.querySelector('#sign-in')
const signOut = document.querySelector('#sign-out')
const redirectTo = new URL('/', location.origin).href
const callback = new URL(location.href)
history.replaceState(null, '', redirectTo)

function render(message, signedIn = false) {
  statusNode.textContent = message
  signIn.disabled = signedIn
  signOut.hidden = !signedIn
  signOut.disabled = false
}

async function compareGoogleSubject(auth, baselineKey) {
  const { data, error } = await auth.getUser()
  if (error) return 'Could not verify the current user with Supabase.'

  const identities = data.user?.identities?.filter(identity => identity.provider === 'google') ?? []
  const subject = identities[0]?.id
  if (identities.length !== 1 || typeof subject !== 'string' || !subject.trim()) {
    return 'Could not verify a single Google subject.'
  }

  const baseline = sessionStorage.getItem(baselineKey)
  if (baseline === null) {
    sessionStorage.setItem(baselineKey, subject)
    return 'Google subject recorded. Sign out and sign in again with the same account.'
  }
  return baseline === subject ? 'Google subject matched.' : 'Google subject changed.'
}

async function start() {
  if (!crypto.subtle) throw new Error('PKCE requires Web Crypto.')
  const response = await fetch('/config.json')
  if (!response.ok) throw new Error('Missing proof configuration.')
  const { supabaseUrl, publicKey } = await response.json()
  const storageKey = `timebox-web-auth-proof:${supabaseUrl}`
  const { auth } = supabase.createClient(supabaseUrl, publicKey, {
    auth: {
      flowType: 'pkce',
      detectSessionInUrl: false,
      storage: sessionStorage,
      storageKey,
    },
  })

  signIn.addEventListener('click', async () => {
    signIn.disabled = true
    statusNode.textContent = 'Opening Google sign-in…'
    const { error } = await auth.signInWithOAuth({ provider: 'google', options: { redirectTo } })
    if (error) render('Could not start Google sign-in. Try again.')
  })

  signOut.addEventListener('click', async () => {
    signOut.disabled = true
    const { error } = await auth.signOut({ scope: 'local' })
    render(error ? 'Signed out in this tab. Supabase could not revoke the session.' : 'Signed out.')
  })

  const code = callback.searchParams.get('code')
  let message = 'Signed out.'
  let exchanged = false
  if (callback.hash || callback.searchParams.has('error') || callback.searchParams.has('error_code')) {
    message = 'Google sign-in was canceled or failed.'
  } else if (code) {
    const { error } = await auth.exchangeCodeForSession(code)
    exchanged = !error
    if (error) message = 'Could not exchange the sign-in code. Start Google sign-in again.'
  }

  const { data, error } = await auth.getSession()
  if (error) {
    render('Could not restore the session. Start Google sign-in again.')
  } else if (data.session) {
    if (exchanged) message = await compareGoogleSubject(auth, `${storageKey}:google-subject`)
    else if (message === 'Signed out.') message = 'Session restored. Sign out to start another Google sign-in.'
    render(message, true)
  } else {
    render(message)
  }
}

start().catch(() => {
  statusNode.textContent = 'Could not load the auth proof. Serve it on the documented localhost URL.'
})
