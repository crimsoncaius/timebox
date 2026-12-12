import { useState, useSyncExternalStore, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Layout } from '../../components/Layout'
import { ContextualHelp } from '../../components/ContextualHelp'
import { fetchJson } from '../../lib/api/client'
import { getActivityRepository } from '../activity/activityRepository'
import { QuickFailures } from './QuickFailures'
import { AssistantConversation } from './AssistantTranscript'
import { ChangeHistory } from './ChangeHistory'
import { ReviewCorrectionDialog } from './ReviewCorrectionDialog'
import { ReviewDetailsDialog } from './ReviewDetailsDialog'
import type { ReviewPage } from './reviewRows'
import { TrackingReceipts, type OpenReceipt } from './TrackingReceipts'
import './assistant.css'

type ReviewView = 'needs-review' | 'all-changes' | 'reviewed-receipts'

export function AssistantPage({ conversation }: { conversation?: ReactNode } = {}) {
  const [params, setParams] = useSearchParams()
  const reviewing = params.get('view') === 'review'
  function select(review: boolean) {
    const next = new URLSearchParams(params)
    if (review) next.set('view', 'review')
    else {
      next.delete('view')
      next.delete('review_tab')
    }
    setParams(next)
  }
  return <Layout><section className="assistant-page">
    <header><h1>Assistant</h1></header>
    <nav aria-label="Assistant sections" className="assistant-tabs">
      <button type="button" aria-current={!reviewing ? 'page' : undefined} onClick={() => select(false)}>Conversation</button>
      <button type="button" aria-current={reviewing ? 'page' : undefined} onClick={() => select(true)}>Review</button>
    </nav>
    <div hidden={reviewing}>{conversation ?? <AssistantConversation getScreen={() => ({ page: 'assistant' })} />}</div>
    {reviewing && <ReviewHub />}
  </section></Layout>
}

export function ChangeHistoryPage({ plannerOnly }: { plannerOnly: boolean }) {
  return <Layout><section className="assistant-page"><ReviewHub standalone plannerOnly={plannerOnly} /></section></Layout>
}

function ReviewHub({ standalone = false, plannerOnly = false }: { standalone?: boolean; plannerOnly?: boolean }) {
  const [params, setParams] = useSearchParams()
  const tab = params.get('review_tab')
  const defaultView = standalone ? 'all-changes' : 'needs-review'
  const view = tab === 'reviewed-receipts' && !plannerOnly ? tab :
    tab === 'all-changes' || tab === 'needs-review' ? tab : defaultView
  const Heading = standalone ? 'h1' : 'h2'
  const [refreshKey, setRefreshKey] = useState(0)
  const refresh = () => setRefreshKey(current => current + 1)
  function select(nextView: ReviewView) {
    const next = new URLSearchParams(params)
    if (nextView === defaultView) next.delete('review_tab')
    else next.set('review_tab', nextView)
    setParams(next)
  }
  return <section aria-labelledby="change-history-heading" className="assistant-review">
    <div className="assistant-review-heading">
      <div>
        <div className="flex items-center gap-2">
          <Heading id="change-history-heading">Change History</Heading>
          {view === 'needs-review' && !plannerOnly ? <ContextualHelp title="Review activity">
            <p>Correct anything that doesn’t look right.</p>
            <p>Marking a change reviewed doesn’t undo it. It stays in All changes.</p>
          </ContextualHelp> : <ContextualHelp title="Review changes">Marking a change reviewed doesn’t undo it. It stays in All changes.</ContextualHelp>}
        </div>
        {view === 'reviewed-receipts' && <p>Revisit reviewed tracking receipts and past commands.</p>}
      </div>
      <button type="button" onClick={refresh}>Refresh</button>
    </div>
    <div className="assistant-review-toolbar">
      <div className="assistant-filters" role="group" aria-label="Change History view">
        <button type="button" aria-pressed={view === 'all-changes'} onClick={() => select('all-changes')}>All changes</button>
        <button type="button" aria-pressed={view === 'needs-review'} onClick={() => select('needs-review')}>Needs review</button>
      </div>
      {!plannerOnly && view !== 'needs-review' && <button type="button" className="assistant-review-archive"
        onClick={() => select(view === 'all-changes' ? 'reviewed-receipts' : 'all-changes')}>
        {view === 'all-changes' ? 'Reviewed receipts' : 'Back to all changes'}
      </button>}
    </div>
    <ReviewContent key={view} view={view} refreshKey={refreshKey} onSaved={refresh} plannerOnly={plannerOnly} onReview={() => select('needs-review')} />
  </section>
}

function ReviewContent({ view, refreshKey, onSaved, plannerOnly, onReview }: { view: ReviewView; refreshKey: number; onSaved: () => void; plannerOnly: boolean; onReview: () => void }) {
  const repository = getActivityRepository()
  const { snapshot } = useSyncExternalStore(repository.subscribe, repository.getSnapshot)
  const [receiptZone, setReceiptZone] = useState<string | null>(null)
  const zone = receiptZone ?? snapshot?.reporting_timezone ?? 'UTC'
  const [receipt, setReceipt] = useState<OpenReceipt | null>(null)
  const pending = view === 'needs-review'

  async function openReceipt(id: number, needsReview: boolean) {
    for (const reviewed of [!needsReview, needsReview]) {
      const page = await fetchJson<ReviewPage>(`/assistant/reviews?reviewed=${reviewed}&before=${id + 1}`)
      const row = page.items.find(item => item.id === id)
      if (row) {
        setReceipt({ row, page, mode: 'details' })
        return
      }
    }
    throw new Error('This tracking receipt is no longer available.')
  }

  return <>
    <p className="assistant-review-zone"><span className="material-symbols-outlined" aria-hidden>schedule</span>Times in {zone}</p>
    {plannerOnly ? <ChangeHistory scope={pending ? 'pending' : 'all'} timezone={zone} refreshKey={refreshKey} /> :
    view === 'all-changes' ? <ChangeHistory scope="all" timezone={zone} refreshKey={refreshKey} onOpenReceipt={openReceipt} onReview={onReview} /> : <>
      <TrackingReceipts reviewed={!pending} refreshKey={refreshKey} onOpen={setReceipt} onTimezone={setReceiptZone} />
      {pending && <section className="assistant-review-group" aria-label="External agent changes">
        <ChangeHistory scope="pending" timezone={zone} refreshKey={refreshKey} />
      </section>}
      <QuickFailures history={!pending} timezone={zone} refreshKey={refreshKey} />
    </>}
    {receipt?.mode === 'details' && <ReviewDetailsDialog key={receipt.row.id} row={receipt.row} zone={receipt.page.timezone}
      onReviewed={() => { setReceipt(null); onSaved() }}
      onClose={() => setReceipt(null)} onAdjust={() => setReceipt({ ...receipt, mode: 'correct' })} />}
    {receipt?.mode === 'correct' && <ReviewCorrectionDialog key={receipt.row.id} row={receipt.row} types={receipt.page.task_types} timezone={receipt.page.timezone}
      onClose={() => setReceipt(null)} onSaved={() => { setReceipt(null); onSaved() }} />}
  </>
}
