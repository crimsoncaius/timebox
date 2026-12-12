import { readFile } from 'node:fs/promises'
import { createServer } from 'node:http'

const host = '127.0.0.1'
const port = 4174
const origin = `http://${host}:${port}`
const publicKey = process.env.SUPABASE_PUBLISHABLE_KEY
if (!/^sb_publishable_[A-Za-z0-9_-]+$/.test(publicKey ?? '')) {
  throw new Error('Set SUPABASE_PUBLISHABLE_KEY to the Supabase publishable key.')
}

const projectOrigin = process.env.SUPABASE_URL ?? ''
const supabaseUrl = URL.canParse(projectOrigin) ? new URL(projectOrigin) : null
if (supabaseUrl?.protocol !== 'https:' || supabaseUrl.href !== `${supabaseUrl.origin}/`) {
  throw new Error('Set SUPABASE_URL to the HTTPS origin of your Supabase project.')
}

const routes = new Map([
  ['/', ['text/html; charset=utf-8', await readFile(new URL('./index.html', import.meta.url))]],
  ['/proof.js', ['text/javascript; charset=utf-8', await readFile(new URL('./proof.js', import.meta.url))]],
  ['/supabase.js', ['text/javascript; charset=utf-8', await readFile(new URL(import.meta.resolve('@supabase/supabase-js/dist/umd/supabase.js')))]],
  ['/config.json', ['application/json', JSON.stringify({ supabaseUrl: supabaseUrl.origin, publicKey })]],
])

createServer((request, response) => {
  const route = routes.get(request.url?.split('?')[0])
  if (request.method !== 'GET' || !route) {
    response.writeHead(404).end()
    return
  }
  const [contentType, body] = route
  response.writeHead(200, {
    'Content-Type': contentType,
    'Cache-Control': 'no-store',
    'Referrer-Policy': 'no-referrer',
  }).end(body)
}).listen(port, host, () => {
  console.log(`Timebox web auth proof: ${origin}/`)
})
