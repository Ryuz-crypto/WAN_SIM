import { Gauge, Network, Palette, Router, Save, Workflow } from 'lucide-react'
import { useState, type CSSProperties } from 'react'
import { api } from './api'
import type { AppearanceSettings } from './types'

type Props = { value: AppearanceSettings; onChange: (value: AppearanceSettings) => void; onNotice: (message: string) => void }
const defaults: AppearanceSettings = { primary: '#01a982', secondary: '#00c8ff', header: '#073b4c', icon: 'router' }
const icons = { router: Router, network: Network, gauge: Gauge, workflow: Workflow }

export function AppearancePanel({ value, onChange, onNotice }: Props) {
  const [draft, setDraft] = useState(value)
  const [busy, setBusy] = useState(false)
  const save = async () => {
    setBusy(true)
    try { const result = await api.updateAppearance(draft); onChange(result); onNotice('Personalización guardada para todos los usuarios.') }
    catch (error) { onNotice(error instanceof Error ? error.message : 'No se pudo guardar la personalización.') }
    finally { setBusy(false) }
  }
  return <section className="workspace appearance-grid">
    <section className="panel"><div className="panel-heading"><div><span className="eyebrow">Identidad visual</span><h1>Personalización</h1></div><Palette size={23} /></div>
      <div className="color-controls"><label>Color principal<input type="color" value={draft.primary} onChange={event => setDraft(current => ({ ...current, primary: event.target.value }))} /></label><label>Color secundario<input type="color" value={draft.secondary} onChange={event => setDraft(current => ({ ...current, secondary: event.target.value }))} /></label><label>Encabezado<input type="color" value={draft.header} onChange={event => setDraft(current => ({ ...current, header: event.target.value }))} /></label></div>
      <span className="field-label">Icono principal</span><div className="icon-picker">{Object.entries(icons).map(([name, Icon]) => <button key={name} className={draft.icon === name ? 'selected' : ''} title={name} onClick={() => setDraft(current => ({ ...current, icon: name as AppearanceSettings['icon'] }))}><Icon size={22} /></button>)}</div>
      <div className="button-row"><button className="secondary-button" onClick={() => setDraft(defaults)}>Restablecer</button><button className="primary-button" disabled={busy} onClick={() => void save()}><Save size={16} />Guardar apariencia</button></div>
    </section>
    <section className="panel brand-preview" style={{ '--preview-primary': draft.primary, '--preview-secondary': draft.secondary, '--preview-header': draft.header } as CSSProperties}><span>Vista previa</span><div>{(() => { const Icon = icons[draft.icon]; return <Icon size={30} /> })()}<div><strong>RYUZ WAN SIM - Panel de Control</strong><small>Powered by 200BN · Emilio Abundis</small></div></div><p>La atribución permanece visible con cualquier combinación de colores o icono.</p></section>
  </section>
}
