import { createServer } from 'node:http'
import { randomBytes } from 'node:crypto'
import { Provider, errors } from 'oidc-provider'

const resource = process.env.PROOF_RESOURCE ?? 'https://timebox.example/mcp'
const scopes = ['timebox', 'timebox.write']
const secret = randomBytes(32).toString('hex')
const server = createServer()
server.listen(0, '127.0.0.1', () => {
  const issuer = `http://127.0.0.1:${server.address().port}`
  const provider = new Provider(issuer, {
    scopes: ['openid', 'offline_access', ...scopes],
    clientDefaults: { application_type: 'native' },
    clients: [{
      client_id: 'verifier', client_secret: secret, redirect_uris: [],
      grant_types: [], response_types: [], token_endpoint_auth_method: 'client_secret_basic',
    }],
    cookies: { keys: [randomBytes(32).toString('hex')] },
    findAccount: async (_, accountId) => ({ accountId, claims: async () => ({ sub: accountId }) }),
    interactions: { url: (_, interaction) => `/approve/${interaction.uid}` },
    issueRefreshToken: async (_, client) => client.grantTypeAllowed('refresh_token'),
    features: {
      devInteractions: { enabled: false },
      registration: { enabled: true },
      revocation: { enabled: true },
      introspection: {
        enabled: true,
        allowedPolicy: async (_, client, token) => client.clientId === 'verifier' && token.kind === 'AccessToken',
      },
      resourceIndicators: {
        enabled: true,
        getResourceServerInfo: async (_, target) => {
          if (target !== resource) throw new errors.InvalidTarget()
          return { scope: scopes.join(' '), audience: target, accessTokenFormat: 'opaque' }
        },
      },
    },
  })
  const handle = provider.callback()
  server.on('request', async (request, response) => {
    if (!request.url.startsWith('/approve/')) return handle(request, response)
    try {
      const { prompt, params, session, uid } = await provider.interactionDetails(request, response)
      if (request.method !== 'POST' || request.url !== `/approve/${uid}` || params.resource !== resource) {
        return response.writeHead(400).end()
      }
      const user = await fetch(`${process.env.PROOF_AUTH}/user`, {
        headers: { authorization: request.headers.authorization }, redirect: 'error',
      })
      if (!user.ok) return response.writeHead(401).end()
      const { id } = await user.json()
      if (prompt.name === 'login') {
        return await provider.interactionFinished(request, response, { login: { accountId: id } }, { mergeWithLastSubmission: false })
      }
      if (prompt.name !== 'consent' || session.accountId !== id) return response.writeHead(403).end()
      const grant = new provider.Grant({ accountId: id, clientId: params.client_id })
      const requested = params.scope.split(' ')
      const approved = requested.filter(scope => scope === 'timebox' || (scope === 'timebox.write' && request.headers['x-proof-write'] === 'yes'))
      grant.addResourceScope(resource, approved)
      grant.addOIDCScope(approved)
      if (requested.includes('timebox.write') && !approved.includes('timebox.write')) {
        grant.rejectResourceScope(resource, 'timebox.write')
        grant.rejectOIDCScope('timebox.write')
      }
      await provider.interactionFinished(request, response, { consent: { grantId: await grant.save() } }, { mergeWithLastSubmission: true })
    } catch (error) {
      console.error(error.name)
      response.writeHead(500).end()
    }
  })
  console.log(JSON.stringify({ issuer, secret }))
})
