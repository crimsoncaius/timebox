import { stage } from './localCommands'
const waiting = 'Saved on this device · Waiting for connection. Open Notifications to edit or cancel.'
import { refreshCommands, type Command } from './commands'
import { AssistantQuestion } from './AssistantQuestion'
import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { untrackedGaps } from '../../components/DayTimelineGaps'
import { fetchJson, fetchVoid } from '../../lib/api/client'
import { formatBlockDuration } from '../../lib/duration'
import { calendarIsoDateInTimeZone, minuteInTimeZone } from '../../lib/time'
import { activityDay } from '../activity/activityDay'
import { getActivityRepository, type ActivitySnapshot } from '../activity/activityRepository'
import { AssistantCards } from './AssistantCards'
import { applyAssistantEvent, hasAssistantReply, type Exchange } from './assistantExchange'
import { MarkdownAnswer } from './MarkdownAnswer'
import { assistantCapabilities, assistantError, post, streamAssistant } from './assistantStream'
import { ConversationHistory, SavedProposalStates, SavedReadCards } from './ConversationHistory'
import { currentEndpoint, endpoint, restoreServerProposals, useConversationHistory, type SavedAttempt, type Transcript } from './useConversationHistory'
import { TaskProposalCard } from './TaskProposalCard'
import { TaskProposalStore } from './taskProposals'
import { TrackingProposalCard } from './TrackingProposalCard'
import { createTaskSubmissions, type TaskSubmissionStore } from './taskSubmissions'
import { SavedTaskResults } from './SavedTaskResults'
import { ServerProposalCard } from './ServerProposalCard'
import type { AssistantScreen } from './assistantScreen'
import './assistant-transcript.css'

type ActiveRun = {
  accepted: Promise<string | null>
  id: string; controller: AbortController; messagesStarted: boolean;
  stopBeforeMessages: boolean; stopRequest?: Promise<boolean>;
}

type ScreenProps = {
  requested?: Pick<Command, 'run_id' | 'conversation_id'>
  result?: Command
  getScreen?: () => AssistantScreen | undefined
  onNavigation?: (data: Record<string, unknown>) => void
}

const starterDate = new Intl.DateTimeFormat(undefined, { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' })

function conversationStarters(screen: AssistantScreen | undefined, now: Date, snapshot: ActivitySnapshot | null) {
  const timezone = snapshot?.reporting_timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone
  const today = calendarIsoDateInTimeZone(now, timezone)
  const date = screen?.page === 'day' ? screen.date ?? today : today
  const day = date === today ? 'today' : date
  const ready = screen?.page === 'day' && screen.tasks?.length
  const trackedDay = snapshot && activityDay(date, snapshot, null, now.getTime())
  const gaps = trackedDay ? untrackedGaps(trackedDay, today, now, minuteInTimeZone(now.toISOString(), timezone)) : []
  const minutes = gaps.reduce((total, gap) => total + (Date.parse(gap.end_at) - Date.parse(gap.start_at)) / 60_000, 0)
  return {
    dateLabel: starterDate.format(new Date(`${date}T00:00:00Z`)),
    prompts: [
      { category: 'Day', text: `Help me plan ${day} from ${ready ? `${ready} Ready to Plan ${ready === 1 ? 'task' : 'tasks'}` : 'my Ready to Plan tasks'}` },
      { category: 'Tracking', text: minutes > 0 ? `Review ${formatBlockDuration(minutes)} of untracked time for ${day}` : `Review my tracked time for ${day}` },
      { category: 'Trends', text: 'Compare planned vs. actual hours this week' },
    ],
  }
}

export function AssistantConversation(props: ScreenProps) {
  const [submissions] = useState(createTaskSubmissions)
  return <AssistantTranscript {...props} submissions={submissions} savedTaskResults={<SavedTaskResults store={submissions} />} />
}

export function AssistantTranscript({ savedTaskResults, submissions, getScreen, onNavigation, requested, result }: ScreenProps & { savedTaskResults?: ReactNode; submissions?: TaskSubmissionStore }) {
  const repository = getActivityRepository()
  const { snapshot } = useSyncExternalStore(repository.subscribe, repository.getSnapshot)
  const [draft, setDraft] = useState('')
  const [earlier, setEarlier] = useState('')
  const [ask, setAsk] = useState(false)
  const [exchanges, setExchanges] = useState<Exchange[]>([])
  const [busy, setBusy] = useState(false)
  const [reading, setReading] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [closing, setClosing] = useState(false)
  const [controlError, setControlError] = useState('')
  const [canClose, setCanClose] = useState(false)
  const [tasks] = useState(() => new TaskProposalStore(submissions))
  const restore = useCallback((attempts: SavedAttempt[], id: string | null) => {
    const restored: Exchange[] = attempts.map(a => ({
      run: a.run_id, question: a.question, answer: a.answer, askUser: a.ask_user, error: a.error ?? undefined,
      serverProposals: id ? restoreServerProposals(a, id) : [],
      taskOperation: a.task_proposals[0]?.review.operation_id,
      status: a.status === 'completed' ? 'complete' : a.status, cards: [], saved: a,
    }))
    tasks.restore(attempts.flatMap(attempt => attempt.task_proposals))
    setEarlier('')
    setExchanges(restored)
    setCanClose(attempts.length > 0)
    setControlError('')
  }, [tasks])
  const history = useConversationHistory(restore)
  const { current: conversation, previous } = history
  const ambient = history.thread?.surface === 'ambient'
  const composerBlocked = ambient || history.loading || history.closed || history.restoreFailed || closing
  const active = useRef<ActiveRun | null>(null)
  const closingRef = useRef(false)
  const freshConversation = useRef(false)
  const input = useRef<HTMLInputElement>(null)
  useEffect(() => () => {
    active.current?.controller.abort()
    active.current = null
  }, [])

  const shown = useRef<ScreenProps['requested']>(undefined)
  const scrolled = useRef<ScreenProps['requested']>(undefined)
  useEffect(() => {
    if (!requested || requested !== shown.current || requested === scrolled.current || history.loading) return
    const el = document.querySelector('[data-exchange="' + requested.run_id + '"]')
    if (el) {
      scrolled.current = requested
      el.scrollIntoView?.({ block: 'center' })
    }
  }, [requested, exchanges, history.loading])
  const latestResult = useRef<Command | null>(null)
  const markEarlier = useCallback((run: string) => {
    const el = document.querySelector('[data-exchange="' + run + '"]')
    if (el && el.getBoundingClientRect().bottom < 0) setEarlier(run)
  }, [])
  useEffect(() => {
    if (history.loading || closing || !result || result === latestResult.current ||
        result.conversation_id !== conversation.current || !result.conversation_id) return
    if (active.current?.id === result.run_id) return
    latestResult.current = result
    const id = result.conversation_id
    // A later answer can arrive while the earlier SSE response is still streaming.
    // Only replace finished slots. Keep the live stream and unsent drafts mounted.
    void fetchJson<Transcript>(endpoint + '/' + id).then(saved => {
      if (conversation.current !== id) return
      const done = saved.attempts.filter(item => item.status !== 'running' && item.run_id !== active.current?.id)
      for (const item of done) {
        if (item.status === 'completed' && !item.acknowledged && !previous.current.includes(item.run_id)) previous.current.push(item.run_id)
      }
      markEarlier(result.run_id)
      if (!active.current) {
        history.show(saved)
        markEarlier(result.run_id)
        return
      }
      setExchanges(all => all.map(item => {
        const a = done.find(entry => entry.run_id === item.run)
        if (!a || item.status !== 'running') return item
        return { ...item, saved: a, answer: a.answer, question: a.question, error: a.error ?? undefined,
          askUser: a.ask_user, serverProposals: restoreServerProposals(a, id),
          status: a.status === 'completed' ? 'complete' : a.status }
      }))
    }).catch(() => setControlError('Refresh the conversation to load the latest answer.'))
  }, [result, conversation, history, closing, previous, markEarlier])
  useEffect(() => {
    if (history.loading || busy || closing) return
    if (requested?.conversation_id && shown.current !== requested) {
      shown.current = requested
      void history.open(requested.conversation_id, false)
    }
  }, [requested, busy, history, closing])

  async function control(action: string, run_id?: string) {
    const id = conversation.current
    if (!id) return
    try {
      const data = await fetchJson<{ conversation_id: string; ask_before?: boolean }>(
        endpoint + '/' + id + '/control', post({ action, run_id }))
      if (id !== conversation.current) return
      if (action === 'continue') await history.open(data.conversation_id)
      else {
        setAsk(!!data.ask_before)
        history.setThread(old => old && { ...old, ask_before: data.ask_before })
      }
    } catch (error) { setControlError(assistantError(error)) }
  }

  async function undo(run: string) {
    try {
      await fetchJson('/assistant/runs/' + run + '/undo', post({}))
      if (conversation.current) await history.open(conversation.current, false)
      void repository.refresh().catch(() => {})
      refreshCommands()
    } catch { setControlError('The affected work changed. Review its current state before undoing.') }
  }

  function update(run: string, change: Partial<Exchange>) {
    setExchanges(all => all.map(exchange => exchange.run === run
      ? { ...exchange, ...change } : exchange))
  }

  async function send(question: string, replyTo?: string) {
    if (closingRef.current || composerBlocked || !question) return
    const id = crypto.randomUUID()
    const screen = getScreen?.()
    const saved = stage({conversation_id:conversation.current,run_id:id,message:question,reply_to:replyTo,
      tracking_mode:replyTo?'confirm':'account',capabilities:assistantCapabilities,screen})
    if (active.current || history.running || exchanges.some(item => item.status === 'running')) {
      const pending = active.current
      setExchanges(all => [...all, { run: id, question, replyTo, answer: '', cards: [], status: 'running' }])
      try {
        const thread = pending ? await pending.accepted : conversation.current
        if (!thread) throw new Error('The conversation could not be opened. Please retry.')
        saved?.thread(thread)
        if (replyTo) await fetchVoid(`${endpoint}/${thread}/runs/${replyTo}/ack`, post({}))
        await fetchJson('/assistant/commands', post({ conversation_id: thread, run_id: id, message: question,
          tracking_mode: replyTo ? 'confirm' : 'account', reply_to: replyTo, capabilities: assistantCapabilities, screen }))
        saved?.remove()
        refreshCommands()
      } catch (error) {
        update(id, { status: 'interrupted', error: saved?.wait(error) ? waiting : assistantError(error) })
      }
      return
    }
    let accept!: (id: string | null) => void
    const accepted = new Promise<string | null>(resolve => { accept = resolve })
    const run: ActiveRun = { id, accepted, controller: new AbortController(), messagesStarted: false, stopBeforeMessages: false }
    active.current = run
    setBusy(true)
    setControlError('')
    const initial: Exchange = { run: run.id, question, replyTo, answer: '', cards: [], status: 'running' }
    let exchange = initial
    setExchanges(all => [...all, initial])
    try {
      const fresh = freshConversation.current
      if (!conversation.current) {
        const request = post({ capabilities: assistantCapabilities })
        const id = freshConversation.current
          ? (await fetchJson<{ conversation_id: string }>(endpoint, request)).conversation_id
          : (await fetchJson<{ id: string }>(currentEndpoint, request)).id
        if (active.current !== run) return
        conversation.current = id
        freshConversation.current = false
        setCanClose(true)
      }
      const conversationId = conversation.current!
      saved?.thread(conversationId)
      const path = `${endpoint}/${conversationId}`
      if (!fresh) {
        const transcript = await fetchJson<Transcript>(path, { signal: run.controller.signal })
        if (active.current !== run) return
        const known = new Set(exchanges.map(item => item.run))
        const blocked = transcript.closed_at
        if (blocked || transcript.attempts.some(item => !known.has(item.run_id))) {
          history.show(transcript)
          if (blocked) {
            saved?.remove()
            setDraft(question)
            return
          }
          setExchanges(all => [...all, initial])
        }
      }
      while (active.current === run && !run.stopBeforeMessages && previous.current.length) {
        await fetchVoid(`${path}/runs/${previous.current[0]}/ack`, post({}))
        if (active.current === run) previous.current.shift()
      }
      if (active.current !== run) return
      if (run.stopBeforeMessages) {
        saved?.remove()
        update(run.id, { status: 'stopped' })
        return
      }

      tasks.beforeSend()
      run.messagesStarted = true
      let navigation: Record<string, unknown> | undefined
      const status = await streamAssistant(`${path}/messages`, run.id, question, run.controller.signal, (kind, data) => {
        if (active.current !== run) return
        if (kind === 'navigation') navigation = data
        if (kind === 'text_delta' && typeof data.dismissed_proposal_id === 'string') {
          setExchanges(all => all.map(item => ({ ...item,
            serverProposals: item.serverProposals?.map(proposal => proposal.id === data.dismissed_proposal_id
              ? { ...proposal, state: { status: 'dismissed' } } : proposal),
          })))
        }
        if (kind === 'tool_started' || kind === 'tool_completed') setReading(kind === 'tool_started')
        const next = applyAssistantEvent(exchange, kind, data, conversationId, tasks)
        if (next !== exchange) {
          exchange = next
          update(run.id, next)
        }
      }, screen, replyTo, () => {saved?.remove();accept(conversationId)})
      if (await run.stopRequest || status === 'stopped') {
        if (active.current === run) {
          tasks.fail(run.id)
          setControlError('')
          update(run.id, { status: 'stopped' })
        }
      } else if (active.current === run) {
        if (!hasAssistantReply(exchange)) throw new Error('Timebox returned an empty response. Please retry.')
        tasks.complete(run.id)
        previous.current.push(run.id)
        markEarlier(run.id)
        update(run.id, { status: 'complete' })
        if (navigation && !input.current?.value) onNavigation?.(navigation)
      }
    } catch (error) {
      const stopped = run.stopBeforeMessages || await run.stopRequest
      if(stopped) saved?.remove()
      const queued=saved?.wait(error)
      if (active.current === run) {
        tasks.fail(run.id)
        update(run.id, stopped ? { status: 'stopped' } : { status: 'interrupted', error: queued ? waiting : assistantError(error) })
      }
    } finally {
      saved?.wait(new DOMException())
      accept(null)
      refreshCommands()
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
    run.stopRequest = fetchVoid(`${endpoint}/${conversation.current}/runs/${run.id}/stop`, post({})).then(() => {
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
      await history.startNew(() => {
        active.current?.controller.abort()
        active.current = null
        freshConversation.current = true
        setDraft('')
        setAsk(false)
        setBusy(false)
        setReading(false)
        setStopping(false)
      })
    } finally {
      closingRef.current = false
      setClosing(false)
      input.current?.focus()
    }
  }

  const last = exchanges.at(-1)
  const pending = exchanges.findLast(exchange => exchange.status === 'complete')
  const starter = !history.loading && !exchanges.length ? conversationStarters(getScreen?.(), new Date(repository.now()), snapshot) : null
  return <div className={`assistant-conversation${starter ? ' assistant-conversation-start' : ''}`}>
    <div className="assistant-conversation-actions">
      <ConversationHistory disabled={busy || history.loading || closing} onOpen={history.open} />
      {(exchanges.length > 0 || conversation.current) && <button type="button" disabled={closing || history.loading || stopping || (busy && !canClose)} onClick={() => void newConversation()}>
        {closing ? 'Closing conversation…' : 'New conversation'}
      </button>}
      {(history.closed || history.running || history.restoreFailed) &&
        <button type="button" disabled={history.loading} onClick={() => void (conversation.current
          ? history.open(conversation.current, history.closed) : history.loadCurrent())}>
          {history.closed ? 'Resume conversation' : 'Refresh conversation'}
        </button>}
    </div>
    {conversation.current && !ambient && <label className="flex items-center gap-2 py-2 text-sm text-on-surface-variant">
      <input type="checkbox" checked={history.thread?.ask_before ?? ask}
        onChange={event => void control(event.target.checked ? 'ask' : 'inherit')} />
      Ask before making changes
    </label>}
    {savedTaskResults}
    {history.loading && !closing && <p role="status">Loading conversation…</p>}
    {history.error && <p role="alert">{history.error}</p>}
    {starter && <div className="assistant-intro">
      <h2>What’s on your mind?</h2>
      <p>Ask about {starter.dateLabel}, schedule Ready to Plan tasks, or review tracked time.</p>
    </div>}
    <div aria-live="polite">{exchanges.map(exchange => <article data-exchange={exchange.run} className="assistant-exchange" key={exchange.run}>
      <p className="assistant-question">{exchange.question}</p>
      {!exchange.saved && exchange.status === 'running' && exchange.run !== active.current?.id && <p>Working…</p>}
      {exchange.saved && <SavedProposalStates attempt={exchange.saved} />}
      {exchange.tracking && <TrackingProposalCard proposal={exchange.tracking} sourceStatus={exchange.status} />}
      {exchange.taskOperation && <TaskProposalCard store={tasks} operationId={exchange.taskOperation} conversationBusy={busy || closing} />}
      {exchange.serverProposals?.map(proposal => <ServerProposalCard key={proposal.id + proposal.state.status} proposal={proposal}
        sourceStatus={exchange.status} readOnly={history.closed || history.loading || closing} />)}
      {exchange.saved ? <SavedReadCards cards={exchange.saved.cards} /> : <AssistantCards key={exchange.cardRevision} cards={exchange.cards} />}
      {exchange.answer && <MarkdownAnswer answer={exchange.answer} />}
      {ambient && exchange.status === 'complete' && <button onClick={() => void control('continue', exchange.run)}>Continue in conversation</button>}
      {(exchange.undoAvailable || exchange.saved?.tracking_result?.undo_available) &&
        <button disabled={busy} onClick={() => void undo(exchange.run)}>Undo</button>}
      {exchange === pending && exchange.askUser && !composerBlocked && !busy &&
        <AssistantQuestion question={exchange.askUser} reply={answer => void send(answer, exchange.run)} />}
      {!exchange.saved && exchange.status === 'stopped' && <p>Response stopped.</p>}
      {exchange.error && <p role="alert">{exchange.error}</p>}
      {exchange === last && exchange.error !== waiting && (exchange.status === 'stopped' || exchange.status === 'interrupted') &&
        <button type="button" disabled={busy || composerBlocked} onClick={() => void send(exchange.question, exchange.replyTo)}>Retry</button>}
    </article>)}</div>
    {busy && <p role="status" className="assistant-tool-status">{stopping ? 'Stopping…' : reading ? 'Reading Timebox data…' : 'Thinking…'}</p>}
    {controlError && <p role="alert">{controlError}</p>}
    {earlier && <button className="assistant-earlier" onClick={() => {
      document.querySelector('[data-exchange="' + earlier + '"]')?.scrollIntoView({ block: 'center' })
      setEarlier('')
    }}>↑ Earlier response ready</button>}
    {!ambient && <form onSubmit={event => {
      event.preventDefault()
      if (closingRef.current || composerBlocked || !draft.trim()) return
      const question = draft.trim()
      setDraft('')
      void send(question, pending?.askUser ? pending.run : undefined)
    }} className="assistant-composer">
      <label className="sr-only" htmlFor="tracking-command">Message Assistant</label>
      <input ref={input} id="tracking-command" maxLength={4000} value={draft} onChange={event => setDraft(event.target.value)} placeholder={pending?.askUser ? "Answer in your own words…" : "Ask or give an instruction…"} />
        {busy && <button disabled={closing || stopping} type="button" onClick={stop}>Stop</button>}
        <button disabled={composerBlocked || !draft.trim()} type="submit" aria-label="Send →">
            Send <span aria-hidden className="material-symbols-outlined">arrow_forward</span>
          </button>
    </form>}
    {starter && <ul className="assistant-starters" aria-label="Starter prompts" role="list">
      {starter.prompts.map(({ category, text }) => <li key={category}>
        <button type="button" disabled={composerBlocked || busy} onClick={() => {
          setDraft(text)
          input.current?.focus()
        }}>
          <span aria-hidden className="material-symbols-outlined">auto_awesome</span>
          <span>{text}</span>
          <small>{category}</small>
        </button>
      </li>)}
    </ul>}
  </div>
}
