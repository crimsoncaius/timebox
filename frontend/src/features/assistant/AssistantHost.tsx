import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Link, matchPath, useLocation, useNavigate } from 'react-router-dom'
import { AssistantPage } from './AssistantPage'
import { assistantNavigationPath, captureAssistantScreen } from './assistantScreen'
import { AssistantConversation } from './AssistantTranscript'

import { BackgroundCommands } from './BackgroundCommands'
import { openExchange } from './notifications'
import type { Command } from './commands'

export const assistantOpenEvent = 'timebox:assistant-open'

export function AssistantHost() {
  const location = useLocation()
  const navigate = useNavigate()
  const onPage = !!matchPath('/assistant', location.pathname)
  const params = new URLSearchParams(location.search)
  const inReview = onPage && params.get('view') === 'review'
  const [requested, setRequested] = useState<Pick<Command, 'run_id' | 'conversation_id'>>()
  const [result, setResult] = useState<Command>()
  const [conversation] = useState(() => document.createElement('div'))
  const [started, setStarted] = useState(onPage && !inReview)
  const [openedAt, setOpenedAt] = useState<string | null>(null)
  if (!started && onPage && !inReview) setStarted(true)
  if (openedAt && openedAt !== location.key) setOpenedAt(null)
  const overlay = !onPage && openedAt === location.key
  const dialog = useRef<HTMLDialogElement>(null)
  const focusOnPage = useRef(false)
  const currentLocation = useRef(location.key)
  const placeConversation = useCallback((slot: HTMLDivElement | null) => { slot?.append(conversation) }, [conversation])
  const focusComposer = useCallback(() => conversation.querySelector<HTMLInputElement>('#tracking-command')?.focus(), [conversation])

  useLayoutEffect(() => {
    currentLocation.current = location.key
  }, [location.key])

  useLayoutEffect(() => {
    if (onPage && !inReview && focusOnPage.current && started) {
      focusOnPage.current = false
      focusComposer()
    }
    const panel = dialog.current
    if (!overlay || !panel) return
    panel.showModal()
    focusComposer()
    return () => { if (panel.open) panel.close() }
  }, [focusComposer, inReview, onPage, overlay, started])

  useEffect(() => {
    function showExchange(event: Event) {
      setStarted(true)
      setOpenedAt(null)
      setRequested((event as CustomEvent).detail)
    }
    window.addEventListener(openExchange, showExchange)
    function open() {
      if (document.querySelector('dialog[open]') || dialog.current?.closest('[inert]')) return
      setStarted(true)
      if (inReview) {
        focusOnPage.current = true
        const next = new URLSearchParams(location.search)
        next.delete('view')
        next.delete('review_tab')
        void navigate({ pathname: location.pathname, search: next.toString() })
      } else if (onPage) focusComposer()
      else setOpenedAt(location.key)
    }
    function shortcut(event: KeyboardEvent) {
      if (event.defaultPrevented || event.repeat || event.isComposing || event.altKey || !event.shiftKey || !(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'k') return
      event.preventDefault()
      open()
    }
    window.addEventListener(assistantOpenEvent, open)
    window.addEventListener('keydown', shortcut)
    return () => {
      window.removeEventListener(openExchange, showExchange)
      window.removeEventListener(assistantOpenEvent, open)
      window.removeEventListener('keydown', shortcut)
    }
  }, [focusComposer, inReview, location.key, location.pathname, location.search, navigate, onPage])

  const close = () => setOpenedAt(null)
  const work = <BackgroundCommands onResult={setResult} view={item => {
    setStarted(true)
    const date = item.tracking_result?.block_targets?.[0]?.date
    const target = date && assistantNavigationPath({ page: 'day', date })
    if (!target && item.surface !== 'quick') setRequested(item)
    close()
    void navigate(target || (item.surface === 'quick' ? '/' : '/assistant'))
  }} />
  return <>
    {!overlay && work}
    {onPage ? <AssistantPage conversation={<div ref={placeConversation} />} />
      : <dialog ref={dialog} className="assistant-page assistant-overlay" aria-labelledby="assistant-overlay-title"
          onCancel={event => { event.preventDefault(); close() }}>
        <header className="assistant-overlay-header">
          <h2 id="assistant-overlay-title">Assistant</h2>
          <div><Link to="/assistant" onClick={event => {
            if (!event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey) focusOnPage.current = true
          }}>Open conversation</Link><button type="button" onClick={close}>Close</button></div>
        </header>
        <div ref={placeConversation} />
        {overlay && work}
      </dialog>}
    {started && createPortal(<AssistantConversation requested={requested} result={result} getScreen={() => captureAssistantScreen(location)} onNavigation={data => {
      const path = assistantNavigationPath(data)
      if (!path || currentLocation.current !== location.key) return
      close()
      if (path !== location.pathname + location.search) void navigate(path)
    }} />, conversation)}
  </>
}
