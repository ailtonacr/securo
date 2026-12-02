import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { CalendarClock, History, Play, Plus } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { agentAutomations, type AgentAutomation, type AgentAutomationInput } from '@/lib/api'
import { useWorkspace } from '@/contexts/workspace-context'

const initial = (name: string, prompt: string): AgentAutomationInput => ({ name, prompt, frequency: 'weekly', weekday: 6, hour: 19, minute: 0, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC', mode: 'proposal', email: false, detailed_email: false, enabled: true })

export function AutomationsSection({ agentId, onConversation }: { agentId: string; onConversation: (id: string) => void }) {
  const { t } = useTranslation()
  const { current } = useWorkspace()
  const qc = useQueryClient()
  const key = ['agent-automations', current?.id, agentId]
  const list = useQuery({ queryKey: key, queryFn: () => agentAutomations.list(agentId) })
  const [draft, setDraft] = useState<AgentAutomationInput | null>(null)
  const [editing, setEditing] = useState<string | null>(null)
  const [history, setHistory] = useState<AgentAutomation | null>(null)
  const [busy, setBusy] = useState(false)
  const runs = useQuery({ queryKey: [...key, 'runs', history?.id], queryFn: () => agentAutomations.history(agentId, history!.id), enabled: !!history, refetchInterval: history ? 5000 : false })
  const patch = (p: Partial<AgentAutomationInput>) => setDraft(d => d ? { ...d, ...p } : d)
  const action = async (fn: () => Promise<unknown>, after?: () => void) => {
    setBusy(true)
    try { await fn(); await qc.invalidateQueries({ queryKey: key }); after?.(); toast.success(t('automations.saved')) }
    catch { toast.error(t('automations.error')) }
    finally { setBusy(false) }
  }
  const edit = (a: AgentAutomation) => {
    const { name, prompt, frequency, weekday, hour, minute, timezone, mode, email, detailed_email, enabled } = a
    setEditing(a.id); setDraft({ name, prompt, frequency, weekday, hour, minute, timezone, mode, email, detailed_email, enabled })
  }
  const field = 'w-full rounded-md border border-input bg-background px-3 py-2 text-sm'
  return <div className="mx-auto max-w-3xl space-y-4 pb-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div><h2 className="text-lg font-semibold">{t('automations.title')}</h2><p className="text-sm text-muted-foreground">{t('automations.description')}</p></div>
      <Button disabled={!list.data} onClick={() => { setEditing(null); setDraft(initial(t('automations.weeklyTitle'), t('automations.defaultPrompt'))) }}><Plus className="me-1 size-4" />{t('automations.new')}</Button>
    </div>
    {list.isError && <p role="alert" className="text-sm text-destructive">{t('automations.error')}</p>}
    {list.data && !list.data.email_available && <p className="rounded-lg border p-3 text-sm text-muted-foreground">{t('automations.emailUnavailable')}</p>}
    {list.data?.items.map(a => <article key={a.id} className="rounded-xl border bg-card p-4 space-y-3">
      <div className="flex items-start gap-3"><CalendarClock className="mt-1 size-5 text-muted-foreground"/><div className="flex-1"><h3 className="font-medium">{a.name}</h3><p className="text-xs text-muted-foreground">{t(`automations.${a.frequency}`)} · {a.enabled ? t('automations.enabled') : t('automations.paused')}{a.email ? ' · E-mail' : ''}{a.mode === 'auto_category' ? ` · ${t('automations.autoCategory')}` : ''}</p>{a.next_run_at && <p className="text-xs mt-1">{t('automations.next')}: {new Date(a.next_run_at).toLocaleString()}</p>}</div></div>
      <div className="flex flex-wrap gap-2"><Button size="sm" variant="outline" disabled={busy || !a.enabled} onClick={() => void action(() => agentAutomations.run(agentId, a.id), () => setHistory(a))}><Play className="me-1 size-3"/>{t('automations.run')}</Button><Button size="sm" variant="outline" onClick={() => setHistory(a)}><History className="me-1 size-3"/>{t('automations.history')}</Button><Button size="sm" variant="outline" onClick={() => edit(a)}>{t('automations.edit')}</Button><Button size="sm" variant="ghost" disabled={busy} onClick={() => { if (confirm(t('automations.deleteConfirm'))) void action(() => agentAutomations.remove(agentId, a.id)) }}>{t('automations.remove')}</Button></div>
    </article>)}
    <Dialog open={!!draft} onOpenChange={open => { if (!open && !busy) setDraft(null) }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-xl"><DialogHeader><DialogTitle>{t('automations.title')}</DialogTitle></DialogHeader>
        {draft && <form className="space-y-3" onSubmit={e => { e.preventDefault(); void action(() => editing ? agentAutomations.update(agentId, editing, draft) : agentAutomations.create(agentId, draft), () => setDraft(null)) }}>
          <div><Label htmlFor="auto-name">{t('automations.name')}</Label><Input id="auto-name" required maxLength={120} value={draft.name} onChange={e => patch({ name: e.target.value })}/></div>
          <div><Label htmlFor="auto-frequency">{t('automations.frequency')}</Label><select id="auto-frequency" className={field} value={draft.frequency} onChange={e => patch({ frequency: e.target.value as AgentAutomationInput['frequency'] })}>{(['daily','weekly','monthly','after_sync'] as const).map(f => <option key={f} value={f}>{t(`automations.${f}`)}</option>)}</select></div>
          {draft.frequency === 'weekly' && <div><Label htmlFor="auto-weekday">{t('automations.weekday')}</Label><select id="auto-weekday" className={field} value={draft.weekday} onChange={e => patch({ weekday: Number(e.target.value) })}>{Array.from({length:7},(_,i) => <option key={i} value={i}>{new Intl.DateTimeFormat(undefined,{weekday:'long',timeZone:'UTC'}).format(new Date(Date.UTC(2026,0,5+i)))}</option>)}</select></div>}
          {draft.frequency !== 'after_sync' && <div className="grid grid-cols-2 gap-2"><div><Label htmlFor="auto-time">{t('automations.time')}</Label><Input id="auto-time" type="time" required value={`${String(draft.hour).padStart(2,'0')}:${String(draft.minute).padStart(2,'0')}`} onChange={e => { const [hour,minute] = e.target.value.split(':').map(Number); if (Number.isFinite(hour) && Number.isFinite(minute)) patch({hour,minute}) }}/></div><div><Label htmlFor="auto-tz">{t('automations.timezone')}</Label><Input id="auto-tz" required maxLength={80} value={draft.timezone} onChange={e => patch({timezone:e.target.value})}/></div></div>}
          <div><Label htmlFor="auto-prompt">{t('automations.prompt')}</Label><textarea id="auto-prompt" className={field} rows={5} required maxLength={4000} value={draft.prompt} onChange={e => patch({prompt:e.target.value})}/></div>
          <div><Label htmlFor="auto-mode">{t('automations.mode')}</Label><select id="auto-mode" className={field} value={draft.mode} onChange={e => { const mode = e.target.value as AgentAutomationInput['mode']; patch(mode === 'auto_category' ? {mode, email:false, detailed_email:false} : {mode}) }}><option value="read">{t('automations.read')}</option><option value="proposal">{t('automations.proposal')}</option><option value="auto_category">{t('automations.autoCategory')}</option></select></div>
          {draft.mode === 'auto_category' && <p className="rounded-lg border bg-muted/40 p-3 text-sm">{t('automations.autoCategoryHint')}</p>}
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={draft.enabled} onChange={e => patch({enabled:e.target.checked})}/>{t('automations.enabled')}</label>
          {draft.mode !== 'auto_category' && <label className="flex items-center gap-2 text-sm"><input type="checkbox" disabled={!list.data?.email_available && !draft.email} checked={draft.email} onChange={e => patch({email:e.target.checked,detailed_email:e.target.checked && draft.detailed_email})}/> {t('automations.email')}</label>}
          {draft.mode !== 'auto_category' && draft.email && <label className="flex items-start gap-2 text-sm"><input type="checkbox" checked={draft.detailed_email} onChange={e => patch({detailed_email:e.target.checked})}/>{t('automations.detailed')}</label>}
          <Button type="submit" disabled={busy}>{t('automations.save')}</Button>
        </form>}
      </DialogContent>
    </Dialog>
    <Dialog open={!!history} onOpenChange={open => { if (!open) setHistory(null) }}><DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-2xl"><DialogHeader><DialogTitle>{t('automations.history')} · {history?.name}</DialogTitle></DialogHeader>{runs.data?.map(r => <article key={r.id} className="rounded-lg border p-3 space-y-2"><div className="flex justify-between text-sm"><strong>{t(`automations.status_${r.status}`)}</strong><span className="text-muted-foreground">{new Date(r.created_at).toLocaleString()}</span></div>{r.snapshot?.kind !== 'categorization' && <p className="text-xs text-muted-foreground">E-mail: {t(`automations.status_${r.email_status}`)}</p>}{r.snapshot && r.snapshot.kind !== 'categorization' && <p className="text-sm">{r.snapshot.period} · {t('automations.net')}: {new Intl.NumberFormat(undefined,{style:'currency',currency:r.snapshot.currency}).format(r.snapshot.net)}</p>}{r.snapshot?.kind === 'categorization' && <div className="grid grid-cols-2 gap-2 text-xs"><span>{t('automations.categorized')}: <strong>{r.snapshot.categorized.length}</strong></span><span>{t('automations.rulesCreated')}: <strong>{r.snapshot.rules_created.length}</strong></span><span>{t('automations.needsReview')}: <strong>{r.snapshot.needs_review.length}</strong></span><span>{t('automations.remaining')}: <strong>{r.snapshot.remaining}</strong></span></div>}{r.result && <details><summary className="cursor-pointer text-sm font-medium">{t(r.snapshot?.kind === 'categorization' ? 'automations.audit' : 'automations.result')}</summary><p className="mt-2 whitespace-pre-wrap text-sm">{r.result}</p></details>}{r.conversation_id && <Button variant="outline" size="sm" onClick={() => { setHistory(null); onConversation(r.conversation_id!) }}>{t('automations.openChat')}</Button>}</article>)}</DialogContent></Dialog>
  </div>
}
