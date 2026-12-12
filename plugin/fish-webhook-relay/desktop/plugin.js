/**
 * fish-webhook-relay — desktop half. One page in Settings ▸ Plugins:
 * live status, the dev tunnel switch, the tool URLs to paste into Fish, the
 * last tool call, and the optional after-call recap. The plugin.yaml schema
 * form (token, name, calendar, allowlist, recap options) is its "Agent settings" sub-page.
 *
 * Talks only to its own backend (dashboard/plugin_api.py) through ctx.rest.
 */

import {
  Button,
  CopyButton,
  Input,
  ListRow,
  StatusDot,
  ToggleRow,
  useQuery,
  useQueryClient
} from '@hermes/plugin-sdk'
import { useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const STATUS_KEY = ['fish-webhook-relay', 'status']

const text = {
  muted: 'text-xs leading-5 text-(--ui-text-secondary)',
  faint: 'text-xs leading-5 text-(--ui-text-tertiary)',
  heading: 'mt-6 mb-1 text-sm font-semibold text-(--ui-text-primary)',
  mono: 'font-mono text-xs break-all rounded-[3px] px-2 py-1.5 bg-(--ui-bg-quaternary) text-(--ui-text-primary)'
}

function ago(seconds) {
  const s = Math.max(0, Math.round(Date.now() / 1000 - seconds))
  if (s < 60) return `${s}s ago`
  if (s < 3600) return `${Math.round(s / 60)} min ago`
  return `${Math.round(s / 3600)} h ago`
}

function explainEvent(ev) {
  if (!ev || !ev.at) return null
  const what = ev.event || 'request'
  const by = {
    200: 'received; skipped because it isn\'t the summary event (that\'s expected for call.ended)',
    202: 'received; Hermes is working on the recap',
    404: 'rejected: the secret in Fish doesn\'t match the signing secret here (or the webhook name is wrong)',
    502: 'the gateway\'s webhook listener didn\'t answer'
  }
  return `${what} ${ago(ev.at)}: ${by[ev.status] ?? `answered ${ev.status}`}`
}

function Heading({ children }) {
  return jsx('h3', { className: text.heading, children })
}

function Checks({ data }) {
  return jsx('div', {
    className: 'grid gap-1.5 py-2',
    children: data.checks.map(c =>
      jsxs('div', {
        className: 'flex items-center gap-2 text-xs text-(--ui-text-primary)',
        children: [jsx(StatusDot, { tone: c.ok ? 'good' : 'muted' }), jsx('span', { children: c.label })]
      }, c.id)
    )
  })
}

function Copyable({ value }) {
  return jsxs('div', {
    className: 'flex items-start gap-2',
    children: [
      jsx('div', { className: `${text.mono} min-w-0 flex-1`, children: value }),
      jsx(CopyButton, { text: value, label: 'Copy', buttonSize: 'sm' })
    ]
  })
}

function SecretStep({ ctx, data, refresh }) {
  const [value, setValue] = useState('')
  const [generated, setGenerated] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const save = async body => {
    setBusy(true)
    setError('')
    try {
      const res = await ctx.rest('/secret', { method: 'POST', body })
      setValue('')
      setGenerated(res.generated || '')
      refresh()
    } catch (e) {
      setError(String(e?.message || e))
    } finally {
      setBusy(false)
    }
  }

  return jsxs('div', {
    children: [
      jsx(ListRow, {
        title: 'After-call signing secret',
        description: data.secret_set
          ? 'Saved. Fish must use this same secret for the post-call webhook.'
          : 'Only needed for the after-call recap: proves the summary really came from Fish.',
        action: jsxs('div', {
          className: 'flex w-full items-center gap-2',
          children: [
            jsx(Input, {
              className: 'h-7 text-xs',
              type: 'password',
              autoComplete: 'off',
              placeholder: data.secret_set ? '•••••••• saved' : 'Paste a secret (16+ characters)',
              value,
              onChange: e => setValue(e.currentTarget.value)
            }),
            jsx(Button, { size: 'sm', disabled: busy || value.trim().length === 0, onClick: () => save({ value }), children: 'Save' }),
            jsx(Button, { size: 'sm', variant: 'outline', disabled: busy, onClick: () => save({}), children: 'Generate' })
          ]
        })
      }),
      generated
        ? jsxs('div', {
            className: 'grid gap-1.5 pb-2',
            children: [
              jsx('div', { className: text.muted, children: 'New secret saved. Copy it into Fish now; it won\'t be shown again.' }),
              jsx(Copyable, { value: generated })
            ]
          })
        : null,
      error ? jsx('div', { className: 'text-xs text-(--ui-text-danger,var(--destructive))', children: error }) : null
    ]
  })
}

function TunnelStep({ ctx, data, refresh }) {
  const [busy, setBusy] = useState(false)
  const t = data.tunnel
  const toggle = async on => {
    setBusy(true)
    try {
      await ctx.rest('/tunnel', { method: 'POST', body: { enabled: on } })
      refresh()
    } finally {
      setBusy(false)
    }
  }
  let state = 'Off.'
  if (t.enabled && !data.gateway_running) state = 'Waiting for the gateway to start.'
  else if (t.state === 'starting') state = 'Starting…'
  else if (t.state === 'on') state = `On: ${t.url}`
  else if (t.state === 'error') state = `Problem: ${t.error}`
  const modeNote = `Microsoft Dev Tunnel "${t.id}": the address stays the same across restarts. First time only, log in on this machine: devtunnel user login -g -d`

  return jsxs('div', {
    children: [
      jsx(ToggleRow, {
        checked: t.enabled,
        disabled: busy,
        label: 'Public tunnel',
        description: 'Gives Fish a public https address that reaches the relay on this machine.',
        onChange: toggle
      }),
      jsx('div', { className: text.muted, children: state }),
      jsx('div', { className: text.faint, children: modeNote })
    ]
  })
}

const PROFILES_KEY = ['fish-webhook-relay', 'profiles']

function ProfilePicker({ ctx }) {
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: PROFILES_KEY, queryFn: () => ctx.rest('/profiles') })
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState('')
  if (!data) return null
  const pick = async name => {
    setBusy(true)
    setNote('')
    try {
      const res = await ctx.rest('/profile', { method: 'POST', body: { name } })
      setNote(res.created_api_key ? `Gave "${name}" its own API server key.` : 'Saved.')
      qc.invalidateQueries({ queryKey: PROFILES_KEY })
    } catch (e) {
      setNote(String(e?.message || e))
    } finally {
      setBusy(false)
    }
  }
  return jsx(ListRow, {
    title: 'Hermes profile that answers',
    description: note || 'Which of your Hermes profiles (its memory, skills and tools) answers the voice agent.',
    action: jsx('select', {
      className: 'h-7 rounded-[3px] border border-(--ui-border-primary) bg-(--ui-bg-quaternary) px-2 text-xs text-(--ui-text-primary)',
      disabled: busy,
      value: data.current,
      onChange: e => pick(e.currentTarget.value),
      children: data.profiles.map(p => jsx('option', { value: p, children: p }, p))
    })
  })
}

function ToolsStep({ ctx, data }) {
  return jsxs('div', {
    className: 'grid gap-2',
    children: [
      jsx('div', {
        className: text.muted,
        children: 'Add these as webhook tools on your Fish agent (or run the setup script in the web demo). Method POST, execution mode Background, an Authorization header of type Bearer with your tool token (Fish keeps Bearer values hidden), plus the custom header X-Tunnel-Skip-AntiPhishing-Page: true.'
      }),
      ...data.tools.map(t =>
        jsxs('div', {
          className: 'grid gap-1',
          children: [
            jsx('div', { className: text.faint, children: t.label }),
            t.url ? jsx(Copyable, { value: t.url }) : jsx('div', { className: text.faint, children: 'Appears once the tunnel is on.' })
          ]
        }, t.id)
      ),
      jsx('div', {
        className: text.faint,
        children: `Calendar used: "${data.calendar_name}". Ask Hermes on phone calls: ${data.allowed_callers ? `only ${data.allowed_callers}` : 'any caller (set an allowlist under Agent settings)'}.`
      }),
      jsx(ProfilePicker, { ctx })
    ]
  })
}

function explainTool(t) {
  if (!t || !t.at) return null
  return `${t.tool} ${ago(t.at)}: ${t.status === 200 ? 'answered' : `status ${t.status}`}${t.detail ? ` (${t.detail})` : ''}`
}

function RecapStep({ ctx, data, refresh }) {
  return jsxs('div', {
    className: 'grid gap-2',
    children: [
      jsx('div', {
        className: text.muted,
        children: 'Optional. Fish can also post a summary when a call ends, and Hermes sends you a recap (to ' + data.deliver_to + '). Skip this unless you want it.'
      }),
      jsx(SecretStep, { ctx, data, refresh }),
      data.fish_url
        ? jsxs('div', { className: 'grid gap-1', children: [
            jsx('div', { className: text.faint, children: 'Fish > Agent > Webhooks > Post-call: URL below, same secret, then Publish.' }),
            jsx(Copyable, { value: data.fish_url })
          ] })
        : null
    ]
  })
}

function BeforeYouStart({ data }) {
  if (data.webhook.enabled && data.gateway_running) return null
  const cmd = data.enable_cmd || 'hermes config set platforms.webhook.enabled true'
  return jsxs('div', {
    className: 'grid gap-2 pb-2',
    children: [
      jsx(Heading, { children: 'Before you start' }),
      !data.webhook.enabled
        ? jsxs('div', {
            className: 'grid gap-1.5',
            children: [
              jsx('div', {
                className: text.muted,
                children: data.multiplex
                  ? 'This Hermes runs one gateway for all profiles, so webhooks are turned on once in the default profile. Run this, then restart the gateway:'
                  : 'Turn on webhooks for this profile (once), then restart the gateway:'
              }),
              jsx(Copyable, { value: cmd })
            ]
          })
        : null,
      jsx('div', {
        className: text.muted,
        children: data.webhook.enabled
          ? 'Webhooks are on, but the gateway hasn\'t started the relay yet. Restart the gateway once (it loads new plugins only at startup). This page refreshes by itself.'
          : 'The relay and tunnel run inside the gateway, so it must be running and restarted after the change above. This page refreshes by itself.'
      })
    ]
  })
}

function Page({ ctx }) {
  const qc = useQueryClient()
  const { data, error, isLoading } = useQuery({
    queryKey: STATUS_KEY,
    queryFn: () => ctx.rest('/status'),
    refetchInterval: 3000
  })
  const refresh = () => qc.invalidateQueries({ queryKey: STATUS_KEY })

  if (isLoading) return jsx('div', { className: text.muted, children: 'Loading…' })
  if (error || !data)
    return jsx('div', {
      className: text.muted,
      children: 'Couldn\'t reach the plugin backend. Make sure fish-webhook-relay is turned on for this profile, then reopen this page.'
    })

  const last = explainEvent(data.last_event)
  const lastTool = explainTool(data.last_tool)
  return jsxs('div', {
    className: 'grid max-w-3xl gap-1 pb-8',
    children: [
      jsx('p', {
        className: text.muted,
        children:
          'Lets your Fish Audio voice agent talk to Hermes mid-call: ask it anything, read your calendar, book events. Each dot turns green when that part is ready.'
      }),
      jsx(Checks, { data }),
      jsx(BeforeYouStart, { data }),
      jsx(Heading, { children: '1. Tunnel' }),
      jsx(TunnelStep, { ctx, data, refresh }),
      jsx(Heading, { children: '2. Tools for your Fish agent' }),
      jsx(ToolsStep, { ctx, data }),
      jsx(Heading, { children: '3. Test it' }),
      jsx('div', { className: text.muted, children: 'Call your agent and ask it something only Hermes knows, or ask about your calendar.' }),
      jsx('div', { className: text.muted, children: lastTool ? `Last tool call: ${lastTool}` : 'No tool call yet.' }),
      jsx(Heading, { children: 'Optional: after-call recap' }),
      jsx(RecapStep, { ctx, data, refresh }),
      jsx('div', { className: text.muted, children: last ? `Last post-call webhook: ${last}` : '' }),
      jsx('div', {
        className: `${text.faint} pt-4`,
        children: 'Tool token, your name, calendar, time zone, caller allowlist and recap options are under Agent settings in the sidebar.'
      })
    ]
  })
}

export default {
  id: 'fish-webhook-relay',
  name: 'Fish Audio relay',
  register(ctx) {
    ctx.registerSettingsPage?.({
      id: 'connect',
      title: 'Fish Audio relay',
      icon: 'radio-tower',
      render: function FishRelaySettings() {
        return jsx(Page, { ctx })
      }
    })
  }
}
