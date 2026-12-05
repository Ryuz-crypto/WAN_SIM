import { Download, FileDown, Play, RefreshCw, Square, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api } from './api'
import type { NetworkInterface, PacketCapture } from './types'

type Props = { interfaces: NetworkInterface[]; canOperate: boolean; isAdmin: boolean; onNotice: (message: string) => void }
const initial = { interface: '', filterMode: 'raw', host: '', network: '', port: 443, protocol: 'tcp', durationSeconds: 60, maxSizeMb: 64 }

// Muestra las capturas de tráfico y permite gestionar su ciclo de vida.
export function CapturePanel({ interfaces, canOperate, isAdmin, onNotice }: Props) {
  const [form, setForm] = useState(initial)
  const [captures, setCaptures] = useState<PacketCapture[]>([])
  const [busy, setBusy] = useState(false)
  // Actualiza la lista de capturas desde el agente.
  const refresh = async () => { try { setCaptures(await api.captures()) } catch (error) { onNotice(error instanceof Error ? error.message : 'No se pudieron consultar las capturas.') } }
  useEffect(() => { if (!form.interface && interfaces[0]) setForm(value => ({ ...value, interface: interfaces[0].name })) }, [interfaces])
  useEffect(() => { void refresh(); const timer = window.setInterval(() => void refresh(), 5000); return () => window.clearInterval(timer) }, [])
  // Envía los filtros y límites del formulario para iniciar una captura.
  const start = async () => {
    setBusy(true)
    try { const result = await api.startCapture(form); onNotice(`Captura ${result.id} iniciada en ${result.interface}.`); await refresh() }
    catch (error) { onNotice(error instanceof Error ? error.message : 'No se pudo iniciar la captura.') }
    finally { setBusy(false) }
  }
  // Detiene, elimina o descarga la captura seleccionada.
  const action = async (capture: PacketCapture, mode: 'stop' | 'delete' | 'download') => {
    try {
      if (mode === 'stop') await api.stopCapture(capture.id)
      else if (mode === 'delete') { if (!window.confirm(`Eliminar ${capture.file_name}?`)) return; await api.deleteCapture(capture.id) }
      else await api.downloadCapture(capture.id)
      onNotice(mode === 'stop' ? 'Captura detenida.' : mode === 'delete' ? 'Archivo PCAP eliminado.' : 'Descarga PCAP preparada.'); await refresh()
    } catch (error) { onNotice(error instanceof Error ? error.message : 'No se pudo operar la captura.') }
  }
  return <section className="workspace capture-grid">
    <section className="panel"><div className="panel-heading"><div><span className="eyebrow">Diagnóstico de paquetes</span><h1>Nueva captura PCAP</h1></div><FileDown size={23} /></div>
      <label>Interfaz<select value={form.interface} onChange={event => setForm(value => ({ ...value, interface: event.target.value }))}><option value="">Seleccionar</option>{interfaces.map(item => <option key={item.name}>{item.name}</option>)}</select></label>
      <label>Filtro<select value={form.filterMode} onChange={event => setForm(value => ({ ...value, filterMode: event.target.value }))}><option value="raw">RAW, todo el tráfico</option><option value="host">Host IP</option><option value="network">Red CIDR</option><option value="port">Puerto</option><option value="protocol">Protocolo</option></select></label>
      {form.filterMode === 'host' && <label>Dirección IP<input placeholder="192.168.1.10" value={form.host} onChange={event => setForm(value => ({ ...value, host: event.target.value }))} /></label>}
      {form.filterMode === 'network' && <label>Red CIDR<input placeholder="10.254.10.0/24" value={form.network} onChange={event => setForm(value => ({ ...value, network: event.target.value }))} /></label>}
      {form.filterMode === 'port' && <label>Puerto<input type="number" min="1" max="65535" value={form.port} onChange={event => setForm(value => ({ ...value, port: Number(event.target.value) }))} /></label>}
      {form.filterMode === 'protocol' && <label>Protocolo<select value={form.protocol} onChange={event => setForm(value => ({ ...value, protocol: event.target.value }))}><option>tcp</option><option>udp</option><option>icmp</option><option>arp</option></select></label>}
      <div className="field-grid"><label>Duración<select value={form.durationSeconds} onChange={event => setForm(value => ({ ...value, durationSeconds: Number(event.target.value) }))}><option value={30}>30 segundos</option><option value={60}>1 minuto</option><option value={300}>5 minutos</option><option value={900}>15 minutos</option><option value={3600}>1 hora</option></select></label><label>Límite<input type="number" min="1" max="128" value={form.maxSizeMb} onChange={event => setForm(value => ({ ...value, maxSizeMb: Number(event.target.value) }))} /><small>MB, máximo 128</small></label></div>
      <p className="security-note">Los archivos caducan automáticamente a los 7 días. La captura se ejecuta en el agente host con parámetros estructurados.</p><button className="primary-button" disabled={!canOperate || busy || !form.interface} onClick={() => void start()}><Play size={16} />Iniciar captura</button>
    </section>
    <section className="panel"><div className="panel-heading"><div><span className="eyebrow">Retención: 7 días</span><h2>Archivos disponibles</h2></div><button className="icon-button light" title="Actualizar capturas" onClick={() => void refresh()}><RefreshCw size={16} /></button></div><div className="capture-list">{captures.map(item => <article key={item.id}><div><strong>{item.interface}</strong><span className={`state ${item.status === 'running' ? 'active' : ''}`}>{item.status}</span></div><p>{item.filter} · {formatBytes(item.size)}</p><small>{new Date(item.created_at).toLocaleString('es-MX')} · expira {new Date(item.expires_at).toLocaleDateString('es-MX')}</small><div className="button-row inline">{item.status === 'running' && canOperate && <button className="secondary-button compact" onClick={() => void action(item, 'stop')}><Square size={14} />Detener</button>}<button className="secondary-button compact" disabled={!item.size} onClick={() => void action(item, 'download')}><Download size={14} />Descargar</button>{isAdmin && <button className="icon-button light danger" title="Eliminar PCAP" onClick={() => void action(item, 'delete')}><Trash2 size={15} /></button>}</div></article>)}{!captures.length && <p className="empty">No hay capturas almacenadas.</p>}</div></section>
  </section>
}

// Formatea una cantidad de bytes en una unidad legible.
function formatBytes(value: number) { return value >= 1024 * 1024 ? `${(value / 1024 / 1024).toFixed(1)} MB` : `${Math.round(value / 1024)} KB` }
