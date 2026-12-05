import { Gauge, ImagePlus, Network, Palette, Router, Save, Trash2, Workflow } from 'lucide-react'
import { useEffect, useState, type CSSProperties } from 'react'
import { api } from './api'
import type { AppearanceSettings } from './types'

type Props = { value: AppearanceSettings; onChange: (value: AppearanceSettings) => void; onNotice: (message: string) => void }
const defaults: AppearanceSettings = {
  primary: '#01a982', secondary: '#00c8ff', header: '#073b4c', background: '#f3f7f8', surface: '#ffffff', text: '#102f3b',
  icon: 'router', font: 'system', panel_name: 'RYUZ WAN SIM - Panel de Control',
  login_message: 'Administra y observa tu laboratorio WAN de forma segura.', brand_image: '',
}
const icons = { router: Router, network: Network, gauge: Gauge, workflow: Workflow }
const fonts = { system: 'Sistema', humanist: 'Humanista', technical: 'Técnica', mono: 'Monoespaciada' }

// Presenta las opciones de marca y apariencia del panel.
export function AppearancePanel({ value, onChange, onNotice }: Props) {
  const [draft, setDraft] = useState(value)
  const [busy, setBusy] = useState(false)
  useEffect(() => setDraft(value), [value])
  // Guarda las preferencias visuales y actualiza la vista con el resultado.
  const save = async () => {
    setBusy(true)
    try { const result = await api.updateAppearance(draft); onChange(result); onNotice('Personalización guardada para todos los usuarios.') }
    catch (error) { onNotice(error instanceof Error ? error.message : 'No se pudo guardar la personalización.') }
    finally { setBusy(false) }
  }
  // Lee la imagen seleccionada para incorporarla a la personalización.
  const loadImage = (file?: File) => {
    if (!file) return
    if (file.size > 512 * 1024) { onNotice('La imagen no puede superar 512 KiB.'); return }
    if (!['image/png', 'image/jpeg', 'image/webp', 'image/svg+xml'].includes(file.type)) { onNotice('Utiliza PNG, JPEG, WebP o SVG.'); return }
    const reader = new FileReader()
    reader.onload = () => setDraft(current => ({ ...current, brand_image: String(reader.result ?? '') }))
    reader.readAsDataURL(file)
  }
  const PreviewIcon = icons[draft.icon]
  const previewStyle = {
    '--preview-primary': draft.primary, '--preview-secondary': draft.secondary, '--preview-header': draft.header,
    '--preview-background': draft.background, '--preview-surface': draft.surface, '--preview-text': draft.text,
  } as CSSProperties
  return <section className="workspace appearance-grid">
    <section className="panel"><div className="panel-heading"><div><span className="eyebrow">Identidad visual</span><h1>Personalización</h1></div><Palette size={23} /></div>
      <div className="field-grid"><label>Nombre del panel<input maxLength={80} value={draft.panel_name} onChange={event => setDraft(current => ({ ...current, panel_name: event.target.value }))} /></label><label>Tipografía<select value={draft.font} onChange={event => setDraft(current => ({ ...current, font: event.target.value as AppearanceSettings['font'] }))}>{Object.entries(fonts).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label></div>
      <label>Mensaje de entrada<textarea maxLength={240} rows={3} value={draft.login_message} onChange={event => setDraft(current => ({ ...current, login_message: event.target.value }))} /></label>
      <div className="color-controls extended"><label>Principal<input type="color" value={draft.primary} onChange={event => setDraft(current => ({ ...current, primary: event.target.value }))} /></label><label>Secundario<input type="color" value={draft.secondary} onChange={event => setDraft(current => ({ ...current, secondary: event.target.value }))} /></label><label>Encabezado<input type="color" value={draft.header} onChange={event => setDraft(current => ({ ...current, header: event.target.value }))} /></label><label>Fondo<input type="color" value={draft.background} onChange={event => setDraft(current => ({ ...current, background: event.target.value }))} /></label><label>Paneles<input type="color" value={draft.surface} onChange={event => setDraft(current => ({ ...current, surface: event.target.value }))} /></label><label>Texto<input type="color" value={draft.text} onChange={event => setDraft(current => ({ ...current, text: event.target.value }))} /></label></div>
      <span className="field-label">Icono principal</span><div className="icon-picker">{Object.entries(icons).map(([name, Icon]) => <button key={name} className={draft.icon === name && !draft.brand_image ? 'selected' : ''} title={name} onClick={() => setDraft(current => ({ ...current, icon: name as AppearanceSettings['icon'], brand_image: '' }))}><Icon size={22} /></button>)}</div>
      <span className="field-label">Imagen o logotipo</span><div className="upload-row"><label className="secondary-button file-button"><ImagePlus size={16} />Subir imagen<input type="file" accept="image/png,image/jpeg,image/webp,image/svg+xml" onChange={event => loadImage(event.target.files?.[0])} /></label>{draft.brand_image && <button className="secondary-button" onClick={() => setDraft(current => ({ ...current, brand_image: '' }))}><Trash2 size={16} />Quitar</button>}</div>
      <div className="button-row"><button className="secondary-button" onClick={() => setDraft(defaults)}>Restablecer</button><button className="primary-button" disabled={busy} onClick={() => void save()}><Save size={16} />Guardar apariencia</button></div>
    </section>
    <section className="panel brand-preview" style={previewStyle}><span>Vista previa</span><div>{draft.brand_image ? <img src={draft.brand_image} alt="Marca personalizada" /> : <PreviewIcon size={30} />}<div><strong>{draft.panel_name}</strong><small>Powered by 200BN · Emilio Abundis</small></div></div><section><strong>Acceso seguro</strong><p>{draft.login_message}</p></section><p>La atribución permanece visible con cualquier identidad visual.</p></section>
  </section>
}
