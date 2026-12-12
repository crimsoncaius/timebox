import assert from 'node:assert/strict'
import { spawn, spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { once } from 'node:events'
import { test } from 'node:test'
import { chromium } from 'playwright'

const localUrl = 'http://127.0.0.1:4174/'
const projectUrl = 'https://supabase.example.test'
const publicKey = 'sb_publishable_auth_proof_test'
const accessToken = 'synthetic-access-token'
const refreshToken = 'synthetic-refresh-token'
const serverOptions = {
  cwd: new URL('.', import.meta.url),
  env: { ...process.env, SUPABASE_URL: projectUrl, SUPABASE_PUBLISHABLE_KEY: publicKey },
}

test('the localhost server rejects a secret key without printing it', () => {
  const secret = 'sb_secret_synthetic_auth_proof_test'
  const result = spawnSync(process.execPath, ['server.mjs'], {
    ...serverOptions,
    env: { ...serverOptions.env, SUPABASE_PUBLISHABLE_KEY: secret },
    encoding: 'utf8',
    timeout: 5_000,
  })
  assert.equal(result.status, 1)
  assert.match(result.stderr, /Set SUPABASE_PUBLISHABLE_KEY/)
  assert.doesNotMatch(result.stdout + result.stderr, new RegExp(secret))
})

test('Google PKCE compares the provider subject across local sign-outs', { timeout: 30_000 }, async t => {
  const server = spawn(process.execPath, ['server.mjs'], {
    ...serverOptions,
    stdio: ['ignore', 'pipe', 'inherit'],
  })
  t.after(() => server.kill())
  await Promise.race([
    once(server.stdout, 'data'),
    once(server, 'exit').then(([code]) => assert.fail(`Proof server exited with code ${code}.`)),
  ])

  const browser = await chromium.launch()
  t.after(() => browser.close())
  const page = await browser.newPage()
  page.setDefaultTimeout(5_000)

  const userId = 'a7aa6d04-9ff5-4f90-b3ab-c65996e569c0'
  const sameSubject = 'synthetic-google-subject-a'
  const otherSubject = 'synthetic-google-subject-b'
  let subject = sameSubject
  let challenge
  let codeExchanges = 0
  let userLookups = 0
  let signOuts = 0
  const user = () => ({
    id: userId,
    email: 'same-email@example.test',
    identities: [subject ? {
      provider: 'google',
      id: subject,
      identity_id: '156cd86c-02b5-40f6-84e6-40914b9dbfd2',
    } : { provider: 'email', id: userId }],
    user_metadata: { sub: sameSubject },
  })

  await page.route(`${projectUrl}/auth/v1/**`, async route => {
    const request = route.request()
    const url = new URL(request.url())
    const headers = {
      'access-control-allow-origin': new URL(localUrl).origin,
      'access-control-allow-headers': '*',
      'access-control-allow-methods': 'GET, POST, OPTIONS',
    }
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers })
    switch (url.pathname) {
      case '/auth/v1/authorize':
        assert.equal(url.searchParams.get('provider'), 'google')
        assert.equal(url.searchParams.get('redirect_to'), localUrl)
        assert.equal(url.searchParams.get('code_challenge_method'), 's256')
        challenge = url.searchParams.get('code_challenge')
        return route.fulfill({ status: 302, headers: { location: `${localUrl}?code=synthetic-code` } })
      case '/auth/v1/token': {
        assert.equal(request.method(), 'POST')
        assert.equal(request.headers().apikey, publicKey)
        assert.equal(url.searchParams.get('grant_type'), 'pkce')
        const { auth_code, code_verifier } = request.postDataJSON()
        assert.equal(auth_code, 'synthetic-code')
        assert.equal(createHash('sha256').update(code_verifier).digest('base64url'), challenge)
        codeExchanges += 1
        return route.fulfill({
          headers,
          json: {
            access_token: accessToken,
            refresh_token: refreshToken,
            provider_token: 'synthetic-provider-token',
            provider_refresh_token: 'synthetic-provider-refresh-token',
            expires_in: 3600,
            user: { id: userId, user_metadata: { sub: sameSubject } },
          },
        })
      }
      case '/auth/v1/user':
        assert.equal(request.headers().authorization, `Bearer ${accessToken}`)
        userLookups += 1
        return route.fulfill({ headers, json: user() })
      case '/auth/v1/logout':
        assert.equal(url.searchParams.get('scope'), 'local')
        signOuts += 1
        if (!subject) {
          return route.fulfill({ status: 400, headers, json: { message: 'synthetic-revoke-error' } })
        }
        return route.fulfill({ status: 204, headers })
      default:
        assert.fail(`Unexpected Supabase request to ${url.pathname}`)
    }
  })

  const signIn = page.getByRole('button', { name: 'Sign in with Google' })
  const signOut = page.getByRole('button', { name: 'Sign out' })
  const readStatus = message => page.getByRole('status').filter({ hasText: message }).waitFor()
  await page.goto(`${localUrl}?error=access_denied&error_description=synthetic-error`)
  await readStatus('Google sign-in was canceled or failed.')
  assert.equal(page.url(), localUrl)
  assert.doesNotMatch(await page.locator('body').innerText(), /synthetic-error/)

  await page.goto(`${localUrl}?code=synthetic-code`)
  await readStatus('Could not exchange the sign-in code.')
  assert.equal(page.url(), localUrl)

  for (const [googleSubject, expected] of [
    [sameSubject, 'Google subject recorded.'],
    [sameSubject, 'Google subject matched.'],
    [otherSubject, 'Google subject changed.'],
    [null, 'Could not verify a single Google subject.'],
  ]) {
    subject = googleSubject
    await signIn.click()
    await readStatus(expected)
    assert.equal(page.url(), localUrl)
    assert.doesNotMatch(await page.locator('body').innerText(), /synthetic-|same-email/)

    await page.reload()
    await readStatus('Session restored.')
    await signOut.click()
    await readStatus(googleSubject ? 'Signed out.' : 'Signed out in this tab. Supabase could not revoke the session.')
    assert.doesNotMatch(await page.locator('body').innerText(), /synthetic-revoke-error/)
    await page.reload()
    await readStatus('Signed out.')
    assert.equal(await signOut.isVisible(), false)
  }

  assert.equal(codeExchanges, 4)
  assert.equal(userLookups, 4)
  assert.equal(signOuts, 4)
})
