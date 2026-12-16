// This pointer lets a cold-start denial erase the last verified partition without reading it.
const deployment = JSON.stringify([import.meta.env.VITE_SUPABASE_URL, import.meta.env.VITE_API_BASE_URL || '/api'])
const lastAccount = 'timebox:sync-account:' + deployment

export const partitionName = (account: string) => 'planner:' + account + ':battle:' + deployment

export function rememberPlanner(account: string) {
  if (import.meta.env.VITE_BATTLE_PLAN_SYNC !== '1') return
  const previous = localStorage.getItem(lastAccount)
  if (previous && previous !== account) forgetPlanner()
  localStorage.setItem(lastAccount, account)
}

export function forgetPlanner() {
  if (import.meta.env.VITE_BATTLE_PLAN_SYNC !== '1') return
  let previous: string | null
  try { previous = localStorage.getItem(lastAccount) } catch { return }
  if (!previous || !globalThis.indexedDB) return
  const removal = indexedDB.deleteDatabase(partitionName(previous))
  removal.onsuccess = () => {
    if (localStorage.getItem(lastAccount) === previous) localStorage.removeItem(lastAccount)
  }
}
