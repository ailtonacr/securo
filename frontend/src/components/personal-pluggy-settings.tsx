import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { connections } from '@/lib/api'

export function PersonalPluggySettings({ configured, onChanged }: { configured: boolean; onChanged: (configured: boolean) => void }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [clientId, setClientId] = useState('')
  const [clientSecret, setClientSecret] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirmRemove, setConfirmRemove] = useState(false)
  const [error, setError] = useState(false)
  const clear = () => { setClientId(''); setClientSecret(''); setError(false); setConfirmRemove(false); setOpen(false) }
  const changed = (value: boolean) => {
    onChanged(value)
    void queryClient.invalidateQueries({ queryKey: ['connections', 'providers'] })
    clear()
  }
  const save = async () => {
    setBusy(true); setError(false)
    try {
      const result = await connections.savePersonalPluggy(clientId, clientSecret)
      changed(result.configured)
      toast.success(t('personalPluggy.saved'))
    } catch { setError(true) }
    finally { setBusy(false) }
  }
  const remove = async () => {
    setBusy(true); setError(false)
    try {
      await connections.removePersonalPluggy()
      changed(false)
      toast.success(t('personalPluggy.removed'))
    } catch { setError(true) }
    finally { setBusy(false) }
  }
  return (
    <section className="space-y-3 rounded-lg border border-border p-3">
      <div className="flex items-center justify-between gap-2">
        <div className="min-w-0">
          <p className="text-sm font-medium">{t('personalPluggy.title')}</p>
          <p className="text-xs text-muted-foreground">{t(configured ? 'personalPluggy.configured' : 'personalPluggy.unconfigured')}</p>
        </div>
        {!open && <Button type="button" variant="outline" size="sm" onClick={() => setOpen(true)}>{t(configured ? 'personalPluggy.manage' : 'personalPluggy.configure')}</Button>}
      </div>
      {open && <form className="space-y-3" onSubmit={(event) => { event.preventDefault(); if (!busy && clientId.trim() && clientSecret.trim()) void save() }}>
        <p className="text-xs text-muted-foreground">{t('personalPluggy.description')}</p>
        <div className="space-y-1">
          <Label htmlFor="personal-pluggy-client-id">Client ID</Label>
          <Input id="personal-pluggy-client-id" value={clientId} onChange={(e) => setClientId(e.target.value)} autoComplete="off" disabled={busy} maxLength={4096} required />
        </div>
        <div className="space-y-1">
          <Label htmlFor="personal-pluggy-client-secret">Client Secret</Label>
          <Input id="personal-pluggy-client-secret" type="password" value={clientSecret} onChange={(e) => setClientSecret(e.target.value)} autoComplete="new-password" disabled={busy} maxLength={4096} required />
        </div>
        {error && <p role="alert" className="text-sm text-destructive">{t('personalPluggy.error')}</p>}
        <div className="flex flex-wrap gap-2">
          <Button type="submit" disabled={busy || !clientId.trim() || !clientSecret.trim()}>{t('personalPluggy.save')}</Button>
          <Button type="button" variant="outline" disabled={busy} onClick={clear}>{t('common.cancel')}</Button>
          {configured && !confirmRemove && <Button type="button" variant="ghost" disabled={busy} onClick={() => setConfirmRemove(true)}>{t('personalPluggy.remove')}</Button>}
        </div>
        {confirmRemove && <div className="space-y-2 rounded-md border border-destructive/40 p-2">
          <p className="text-xs text-muted-foreground">{t('personalPluggy.removeWarning')}</p>
          <Button type="button" variant="destructive" disabled={busy} onClick={() => void remove()}>{t('personalPluggy.confirmRemove')}</Button>
        </div>}
      </form>}
    </section>
  )
}
