import { ContextualHelp } from './ContextualHelp'
import type { ReactNode } from 'react'

export const settingsInputClassName =
  'min-w-[4.5rem] rounded-lg border border-outline-variant/15 bg-surface-container-lowest px-3 py-2 font-body text-sm tabular-nums text-on-surface shadow-inner shadow-black/5 transition-[border-color,box-shadow] placeholder:text-outline focus:border-primary/40 focus:outline-none focus:ring-1 focus:ring-primary/20 disabled:cursor-not-allowed dark:border-dark-outline-variant dark:bg-dark-surface-container-lowest/80 dark:text-dark-on-surface dark:shadow-black/20 dark:focus:border-dark-outline'

export const settingsButtonClassName =
  'shrink-0 rounded-full bg-surface-container px-4 py-2 font-label text-sm font-medium text-on-surface transition-colors hover:bg-surface-container-high focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-primary/30 disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-surface-container dark:bg-dark-surface-container-high dark:text-dark-on-surface dark:hover:bg-dark-surface-container-highest'

export type SettingsScope = 'shared' | 'device'

/** One group of related settings, labelled with where its values live. */
export function SettingsSection({ id, title, scope, description, children }: {
  id: string
  title: string
  scope: SettingsScope
  description?: string
  children: ReactNode
}) {
  return (
    <section
      id={id}
      className="scroll-mt-[4.5rem]"
      aria-labelledby={`${id}-heading`}
      tabIndex={-1}
    >
      <header className="mb-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <h2 id={`${id}-heading`} className="font-headline text-xl font-medium tracking-tight">
          {title}
        </h2>
        <span className="rounded-md bg-surface-container-low px-2 py-1 text-xs text-on-surface-variant dark:bg-dark-surface-container">
          {scope === 'shared' ? 'All devices' : 'This device'}
        </span>
      </header>
      {description && <p className="mb-3 max-w-prose text-sm leading-relaxed text-on-surface-variant">{description}</p>}
      <div className="divide-y divide-outline-variant/25 rounded-lg border border-outline-variant/25 bg-surface-container-lowest dark:divide-dark-outline-variant dark:border-dark-outline-variant dark:bg-dark-surface-container-low [&>form]:p-3.5 [&>section]:m-0 [&>section]:p-3.5">
        {children}
      </div>
    </section>
  )
}

/** A label and description on the left, its control on the right; wide controls wrap below on narrow screens. */
export function SettingsRow({ label, htmlFor, description, disabled, footer, children }: {
  label: string
  htmlFor?: string
  description?: ReactNode
  disabled?: boolean
  footer?: ReactNode
  children?: ReactNode
}) {
  const labelClassName = 'block font-headline text-sm font-medium text-on-surface dark:text-dark-on-surface'
  return (
    <div
      className={[
        'px-3.5 py-2.5 transition-opacity',
        disabled && 'opacity-50',
      ].filter(Boolean).join(' ')}
    >
      <div className="flex min-h-10 flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <div className="min-w-0 flex-[1_1_9rem]">
          {htmlFor ? <label htmlFor={htmlFor} className={labelClassName}>{label}</label> : <p className={labelClassName}>{label}</p>}
          {description && (
            <p className="mt-0.5 text-sm leading-relaxed text-on-surface-variant dark:text-dark-on-surface-variant">{description}</p>
          )}
        </div>
        {children && <div className="flex max-w-full shrink-0 flex-wrap items-center gap-2">{children}</div>}
      </div>
      {footer}
    </div>
  )
}

export function SettingsToggle({ checked, onChange, label, disabled }: {
  checked: boolean
  onChange: (checked: boolean) => void
  label: string
  disabled?: boolean
}) {
  return (
    <label className="relative inline-flex min-h-11 shrink-0 cursor-pointer items-center has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-50">
      <input
        type="checkbox"
        className="peer sr-only"
        checked={checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
        aria-label={label}
      />
      <span
        className="block h-6 w-10 rounded-full border border-outline bg-surface-container-high transition-colors peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-accent peer-checked:border-accent peer-checked:bg-accent dark:border-dark-outline dark:peer-checked:border-accent-dark dark:peer-checked:bg-accent-dark"
        aria-hidden
      />
      <span
        className="pointer-events-none absolute left-1 size-4 rounded-full bg-outline transition-transform peer-checked:translate-x-4 peer-checked:bg-on-accent motion-reduce:transition-none dark:bg-dark-on-surface-variant dark:peer-checked:bg-on-accent-dark"
        aria-hidden
      />
    </label>
  )
}

/** Long explanations stay one click away instead of crowding the rows. */
export function SettingsDetails({ summary, children }: { summary: string; children: ReactNode }) {
  return <div className="flex items-center gap-1 px-4 text-sm text-on-surface-variant dark:text-dark-on-surface-variant">
    <span>{summary}</span><ContextualHelp title={summary}>{children}</ContextualHelp>
  </div>
}

/** Read-only state for a permission or capability the page cannot change itself. */
export function SettingsStatus({ children }: { children: ReactNode }) {
  return (
    <span className="rounded-full bg-surface-container px-3 py-1 font-label text-xs font-medium text-on-surface-variant dark:bg-dark-surface-container-high dark:text-dark-on-surface-variant">
      {children}
    </span>
  )
}
