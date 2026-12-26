import { NotificationSettings } from './NotificationSettings'
import { AssistantSettings } from './AssistantSettings'
import { ChatGPTSettings } from './ChatGPTSettings'
import { useEffect, type ComponentProps } from 'react'
import { Link, useLocation } from 'react-router-dom'
import { BrowserNotificationSettings, CheckInSettings } from '../activity/CheckInSettings'
import { FocusWakeSettings } from '../activity/FocusMode'
import { ReportingTimezoneSettings } from '../activity/ReportingTimezoneSettings'
import { Layout } from '../../components/Layout'
import { SettingsSection } from '../../components/SettingsControls'
import { ApiKeySetting, GoogleCalendar } from '../calendar/GoogleCalendar'
import { multiUser } from '../../lib/plannerSession'
import { AccountSettings } from './AccountSettings'
import { WorkoutPluginSettings } from '../workouts/WorkoutSettings'
import { LocalReminderSettings } from './LocalReminderSettings'

export function SettingsPage() {
  const { hash, search, key } = useLocation()
  const sections: ComponentProps<typeof SettingsSection>[] = [
    { id: 'settings-plugins', title: 'Plugins', scope: 'shared', children: <WorkoutPluginSettings /> },
    { id: 'settings-google', title: 'Google Calendar', scope: 'shared', description: multiUser ? 'Connecting Calendar is separate from signing in to Timebox.' : undefined, children: <GoogleCalendar /> },
    { id: 'settings-day', title: 'Day & time', scope: 'shared', children: <ReportingTimezoneSettings /> },
    { id: 'settings-focus', title: 'Focus & check-ins', scope: 'device', children: <><FocusWakeSettings /><CheckInSettings /></> },
    { id: 'settings-assistant', title: 'Assistant & voice', scope: 'shared', children: <AssistantSettings /> },
    { id: 'settings-notifications', title: 'Notifications', scope: 'device', children: <><NotificationSettings /><BrowserNotificationSettings /></> },
    {
      id: 'settings-reminders',
      title: 'Reminders',
      scope: 'device',
      description: multiUser ? 'Configure account schedules under Notifications.' : 'Keep Timebox open. Daily reminders only appear during the scheduled minute, so a sleeping device can miss them. Allow browser notifications for background tabs.',
      children: multiUser ? <button className="p-4 text-sm text-accent" onClick={() => { const panel=document.querySelector<HTMLDetailsElement>('#account-reminders'); if(panel) { panel.open=true; panel.scrollIntoView() } }}>Reminder schedules</button> : <LocalReminderSettings />,
    },
    ...multiUser ? [] : [{ id: 'settings-connection', title: 'Connection', scope: 'device' as const, children: <><ApiKeySetting /><ChatGPTSettings /></> }],
  ]

  useEffect(() => {
    if (!hash) return
    const section = document.getElementById(hash.slice(1))
    section?.scrollIntoView()
    section?.focus({ preventScroll: true })
  }, [hash, key])

  return (
    <Layout mainClassName="w-full max-w-6xl px-4 py-5 sm:px-6 lg:px-8">
      <h1 className="mb-5 font-headline text-2xl font-medium tracking-tight">Settings</h1>
      <div className="grid gap-6 md:grid-cols-[12.5rem_minmax(0,1fr)] md:gap-7">
        <nav aria-label="Settings sections" className="flex flex-wrap gap-x-1 gap-y-0.5 border-b border-outline-variant/25 pb-3 md:sticky md:top-[4.5rem] md:block md:self-start md:border-r md:border-b-0 md:pr-4 md:pb-0 dark:border-dark-outline-variant">
          {sections.map(({ id, title }, index) => (
            <Link
              key={id}
              to={{ search, hash: `#${id}` }}
              aria-current={hash === `#${id}` || (!hash && index === 0) ? 'location' : undefined}
              className="flex min-h-11 items-center rounded-md px-2.5 text-sm text-on-surface-variant hover:bg-surface-container-low focus-visible:outline-2 focus-visible:outline-accent aria-[current=location]:bg-accent-tint aria-[current=location]:font-medium aria-[current=location]:text-accent dark:hover:bg-dark-surface-container dark:aria-[current=location]:bg-accent-dark-tint dark:aria-[current=location]:text-accent-dark"
            >
              {title}
            </Link>
          ))}
        </nav>
        <div className="min-w-0 space-y-7">
          {multiUser && <AccountSettings />}
          {sections.map((section) => <SettingsSection key={section.id} {...section} />)}
        </div>
      </div>
    </Layout>
  )
}
