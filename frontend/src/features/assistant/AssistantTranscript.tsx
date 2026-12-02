import { useEffect, useRef, useState, type ReactNode } from 'react'
import { fetchJson, fetchVoid } from '../../lib/api/client'
import { AssistantCards } from './AssistantCards'
import { readAssistantCard, type AssistantCard } from './assistantCardData'
import { MarkdownAnswer } from './MarkdownAnswer'
import { assistantCapabilities, assistantError, post, streamAssistant } from './assistantStream'
import './assistant-transcript.css'

type Exchange = {
  run: string; question: string; answer: string; cards: AssistantCard[];
  status: 'running' | 'complete' | 'stopped' | 'interrupted'; error?: string; task?: boolean; tracking?: boolean;
}
type ActiveRun = {
  id: string; controller: AbortController; messagesStarted: boolean;
  stopBeforeMessages: boolean; stopRequest?: Promise<boolean>;
}

export function AssistantTranscript({ savedTaskResults }: { savedTaskResults?: ReactNode }) {
  const [draft, setDraft] = useState('')
  const [exchanges, setExchanges] = useState<Exchange[]>([])
  const [busy, setBusy] = useState(false)
  const [reading, setReading] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [closing, setClosing] = useState(false)
  const [controlError, setControlError] = useState('')
  const [canClose, setCanClose] = useState(false)
  const conversation = useRef<string | null>(null)
  const previous = useRef<string | null>(null)
  const active = useRef<ActiveRun | null>(null)
  const closingRef = useRef(false)
  const input = useRef<HTMLInputElement>(null)
  useEffect(() => () => {
    active.current?.controller.abort()
    active.current = null
  }, [])

  function update(run: string, change: Partial<Exchange> | ((exchange: Exchange) => Partial<Exchange>)) {
    setExchanges(all => all.map(exchange => exchange.run === run
      ? { ...exchange, ...(typeof change === 'function' ? change(exchange) : change) } : exchange))
  }

  async function send(question: string) {
    if (active.current || closingRef.current || !question) return
    const run: ActiveRun = { id: crypto.randomUUID(), controller: new AbortController(), messagesStarted: false, stopBeforeMessages: false }
    active.current = run
    setBusy(true)
    setControlError('')
    setExchanges(all => [...all, { run: run.id, question, answer: '', cards: [], status: 'running' }])
    try {
      if (!conversation.current) {
        const created = await fetchJson<{ conversation_id: string }>('/assistant/conversations', post({ capabilities: assistantCapabilities }))
        if (active.current !== run) return
        conversation.current = created.conversation_id
        setCanClose(true)
      }
      const path = `/assistant/conversations/${conversation.current}`
      if (!run.stopBeforeMessages && previous.current) {
        await fetchVoid(`${path}/runs/${previous.current}/ack`, post({}))
        if (active.current !== run) return
        previous.current = null
      }
      if (active.current !== run) return
      if (run.stopBeforeMessages) {
        update(run.id, { status: 'stopped' })
        return
      }

      run.messagesStarted = true
      let hasResult = false
      const status = await streamAssistant(`${path}/messages`, run.id, question, run.controller.signal, (kind, data) => {
        if (active.current !== run) return
        if (kind === 'text_delta' && typeof data.text === 'string') {
          const { text } = data
          hasResult ||= Boolean(text.trim())
          update(run.id, exchange => ({ answer: exchange.answer + text }))
        }
        if (kind === 'tracking_proposal' || kind === 'task_proposal') hasResult = true
        if (kind === 'tracking_proposal') update(run.id, { tracking: true })
        if (kind === 'task_proposal') update(run.id, { task: true })
        if (kind === 'tool_started' || kind === 'tool_completed') setReading(kind === 'tool_started')
        const card = readAssistantCard(kind, data)
        if (card) {
          hasResult = true
          update(run.id, exchange => ({
            cards: exchange.cards.some(existing => existing.snapshot_id === card.snapshot_id) ? exchange.cards : [...exchange.cards, card],
          }))
        }
      })
      if (await run.stopRequest || status === 'stopped') {
        if (active.current === run) {
          setControlError('')
          update(run.id, { status: 'stopped' })
        }
      } else if (active.current === run) {
        if (!hasResult) throw new Error('Timebox returned an empty response. Please retry.')
        previous.current = run.id
        update(run.id, { status: 'complete' })
      }
    } catch (error) {
      const stopped = run.stopBeforeMessages || await run.stopRequest
      if (active.current === run) update(run.id, stopped ? { status: 'stopped' } : { status: 'interrupted', error: assistantError(error) })
    } finally {
      if (active.current === run) {
        active.current = null
        setBusy(false)
        setReading(false)
        setStopping(false)
      }
    }
  }

  function stop() {
    const run = active.current
    if (!run || run.stopRequest || run.stopBeforeMessages || closingRef.current) return
    setStopping(true)
    setControlError('')
    if (!run.messagesStarted) {
      run.stopBeforeMessages = true
      return
    }
    run.stopRequest = fetchVoid(`/assistant/conversations/${conversation.current}/runs/${run.id}/stop`, post({})).then(() => {
      run.controller.abort()
      return true
    }).catch(() => {
      run.stopRequest = undefined
      if (active.current === run) {
        setControlError('Could not stop the response. Please try again.')
        setStopping(false)
      }
      return false
    })
  }

  async function newConversation() {
    if (closingRef.current || (active.current && !conversation.current)) return
    closingRef.current = true
    setClosing(true)
    setControlError('')
    try {
      if (conversation.current) await fetchVoid(`/assistant/conversations/${conversation.current}`, { method: 'DELETE' })
      active.current?.controller.abort()
      active.current = null
      conversation.current = null
      setCanClose(false)
      previous.current = null
      setExchanges([])
      setDraft('')
      setBusy(false)
      setReading(false)
      setStopping(false)
      input.current?.focus()
    } catch {
      setControlError('Could not close this conversation. Please try again.')
    } finally {
      closingRef.current = false
      setClosing(false)
    }
  }

  const last = exchanges.at(-1)
  return <div className="assistant-conversation">
    {exchanges.length > 0 && <div className="assistant-conversation-actions">
      <button type="button" disabled={closing || stopping || (busy && !canClose)} onClick={() => void newConversation()}>
        {closing ? 'Closing conversation…' : 'New conversation'}
      </button>
    </div>}
    {savedTaskResults}
    {exchanges.length === 0 && <div className="assistant-intro"><h2>What’s on your mind?</h2><p>Ask about your day, your tasks, or your tracked time.</p></div>}
    <div aria-live="polite">{exchanges.map(exchange => <article className="assistant-exchange" key={exchange.run}>
      <p className="assistant-question">{exchange.question}</p>
      {exchange.tracking && <p>Tracking changes need confirmation. Use the Android Assistant to request and confirm this activity change.</p>}
      {exchange.task && <p>Task changes still need confirmation. Use the Android Assistant to request and confirm this task change.</p>}
      <AssistantCards cards={exchange.cards} />
      {exchange.answer && <MarkdownAnswer answer={exchange.answer} />}
      {exchange.status === 'stopped' && <p>Response stopped.</p>}
      {exchange.error && <p role="alert">{exchange.error}</p>}
      {exchange === last && (exchange.status === 'stopped' || exchange.status === 'interrupted') &&
        <button type="button" disabled={busy || closing} onClick={() => void send(exchange.question)}>Retry</button>}
    </article>)}</div>
    {busy && <p role="status" className="assistant-tool-status">{stopping ? 'Stopping…' : reading ? 'Reading Timebox data…' : 'Thinking…'}</p>}
    {controlError && <p role="alert">{controlError}</p>}
    <form onSubmit={event => {
      event.preventDefault()
      if (active.current || closingRef.current || !draft.trim()) return
      const question = draft.trim()
      setDraft('')
      void send(question)
    }} className="assistant-composer">
      <label htmlFor="tracking-command">Message Assistant</label>
      <div>
        <input ref={input} id="tracking-command" maxLength={4000} value={draft} onChange={event => setDraft(event.target.value)} placeholder="What’s on your mind?" />
        {busy ? <button disabled={closing || stopping} type="button" onClick={stop}>Stop</button>
          : <button disabled={closing || !draft.trim()} type="submit">Send →</button>}
      </div>
    </form>
  </div>
}
