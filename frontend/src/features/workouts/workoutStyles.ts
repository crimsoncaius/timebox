export const button = 'inline-flex min-h-10 items-center justify-center gap-1.5 rounded-lg bg-surface-container-low px-3 py-1.5 text-sm font-medium hover:bg-surface-container-high focus-visible:outline-2 focus-visible:outline-accent disabled:cursor-not-allowed disabled:opacity-45 dark:bg-dark-surface-container dark:hover:bg-dark-surface-container-high'
export const primary = 'inline-flex min-h-10 items-center justify-center gap-1.5 rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-on-accent hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent disabled:cursor-not-allowed disabled:opacity-45 dark:bg-accent-dark dark:text-on-accent-dark'
export const recorded = primary.replace('bg-accent', 'bg-done').replace('text-on-accent', 'text-on-done').replace('dark:bg-accent-dark', 'dark:bg-done-dark').replace('dark:text-on-accent-dark', 'dark:text-on-done-dark')
export const input = 'min-h-10 min-w-0 rounded-lg border border-outline-variant/65 bg-surface-container-lowest px-3 py-2 text-sm tabular-nums focus-visible:outline-2 focus-visible:outline-accent dark:border-dark-outline-variant dark:bg-dark-surface'
export const card = 'rounded-xl border border-outline-variant/40 bg-surface-container-lowest p-4 dark:border-dark-outline-variant dark:bg-dark-surface-container-low'
export const muted = 'text-sm text-on-surface-variant dark:text-dark-on-surface-variant'
export const sectionHeading = 'font-headline text-lg font-semibold tracking-tight'

export const actionLink = 'inline-flex min-h-10 items-center justify-center gap-1 rounded-md text-sm font-medium text-accent hover:underline focus-visible:outline-2 focus-visible:outline-accent dark:text-accent-dark'
export const listRow = 'flex min-h-14 w-full min-w-0 items-center gap-3 rounded-lg px-2 py-3 text-left text-sm hover:bg-surface-container-low focus-visible:outline-2 focus-visible:outline-accent dark:hover:bg-dark-surface-container'
export const selectedRow = ' bg-accent-tint text-accent hover:bg-accent-tint dark:bg-accent-dark-tint dark:text-accent-dark dark:hover:bg-accent-dark-tint'
export const rowMeta = 'text-xs leading-5 tabular-nums text-on-surface-variant dark:text-dark-on-surface-variant'
export const rows = 'divide-y divide-outline-variant/30 dark:divide-dark-outline-variant/60'
