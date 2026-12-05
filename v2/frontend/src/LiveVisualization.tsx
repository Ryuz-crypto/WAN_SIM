import { Activity, Eye, Gauge, Radio, Waves } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { api } from './api'
import type { NetworkInterface, Overview } from './types'

type Props = { overview: Overview | null; onOverview: (value: Overview) => void; onNotice: (message: string) => void }
type Samples = Record<string, number[]>

// Extrae los nombres de interfaz previstos por la topología.
function designedInterfaces(overview: Overview | null) {
  const config = overview?.active_configuration?.config
  if (!config) return []
  if (config.topology === 'bridge') return (config.bridge?.pairs ?? []).flatMap(pair => [pair.input, pair.output]).filter(Boolean)
  return (config.l3?.links ?? []).flatMap(link => [link.lan, link.wan]).filter(Boolean)
}

// Selecciona las interfaces de interés para la visualización inicial.
function preferredInterfaces(overview: Overview | null) {
  const interfaces = overview?.interfaces ?? []
  const designed = designedInterfaces(overview)
  const selected = designed.length ? designed : interfaces.filter(item => (item.total_mbps ?? 0) > 0 || item.netem?.active).map(item => item.name)
  return selected.length ? selected : interfaces.map(item => item.name)
}

// Muestrea el estado del host y muestra el tráfico de las interfaces elegidas.
export function LiveVisualization({ overview, onOverview, onNotice }: Props) {
  const [history, setHistory] = useState<Samples>({})
  const [visibleNames, setVisibleNames] = useState<string[]>([])
  const [selectionKey, setSelectionKey] = useState('')
  const interfaces = overview?.interfaces ?? []
  const designKey = `${overview?.active_configuration?.id ?? 'none'}:${interfaces.map(item => item.name).join(',')}`
  useEffect(() => {
    let active = true
    // Consulta el estado actual y añade las mediciones al historial de tráfico.
    const sample = async () => {
      try {
        const next = await api.overview()
        if (!active) return
        onOverview(next)
        setHistory(current => Object.fromEntries(next.interfaces.map(item => [item.name, [...(current[item.name] ?? []), item.total_mbps ?? 0].slice(-30)])))
      } catch (error) { if (active) onNotice(error instanceof Error ? error.message : 'No se pudo actualizar la telemetría.') }
    }
    void sample(); const timer = window.setInterval(() => void sample(), 2000)
    return () => { active = false; window.clearInterval(timer) }
  }, [])
  useEffect(() => {
    if (selectionKey === designKey) return
    setVisibleNames(preferredInterfaces(overview))
    setSelectionKey(designKey)
  }, [designKey, selectionKey, overview])
  const visible = useMemo(() => interfaces.filter(item => visibleNames.includes(item.name)), [interfaces, visibleNames])
  const affected = useMemo(() => interfaces.filter(item => item.netem?.active), [interfaces])
  const aggregate = visible.reduce((total, item) => total + (item.total_mbps ?? 0), 0)
  const preferred = preferredInterfaces(overview)
  // Incluye o retira la interfaz de la lista visible.
  const toggleInterface = (name: string) => setVisibleNames(current => current.includes(name) ? current.filter(value => value !== name) : [...current, name])
  return <section className="workspace realtime-layout">
    <section className="metric-strip"><div><span>Actualización</span><strong><Radio size={16} />2 s</strong></div><div><span>Tráfico en foco</span><strong>{aggregate.toFixed(2)} Mbps</strong></div><div><span>Enlaces degradados</span><strong>{affected.length}</strong></div><div><span>Interfaces visibles</span><strong>{visible.length}</strong></div></section>
    <section className="panel full telemetry-focus"><div className="panel-heading"><div><span className="eyebrow">Filtro local de visualización</span><h2>Foco de interfaces</h2></div><Eye size={22} /></div><p>Al abrir, WAN_SIM muestra las interfaces usadas por la topología activa. Este filtro no cambia el diseño ni el tráfico del host.</p><div className="focus-toolbar"><div className="button-row inline"><button className="secondary-button compact" onClick={() => setVisibleNames(preferred)}><Eye size={15} />Usar interfaces del diseño</button><button className="secondary-button compact" onClick={() => setVisibleNames(interfaces.map(item => item.name))}>Mostrar todas</button><button className="secondary-button compact" onClick={() => setVisibleNames(affected.map(item => item.name))}><Waves size={15} />Sólo degradadas</button></div><span>{visible.length} de {interfaces.length} seleccionadas</span></div><div className="interface-focus-list">{interfaces.map(item => <label key={item.name} className={visibleNames.includes(item.name) ? 'selected' : ''}><input type="checkbox" checked={visibleNames.includes(item.name)} onChange={() => toggleInterface(item.name)} /><span><strong>{item.name}</strong><small>{item.is_management ? 'Administración' : item.netem?.active ? 'Netem activo' : 'Disponible'}</small></span><b>{(item.total_mbps ?? 0).toFixed(2)} Mbps</b></label>)}</div></section>
    <section className="panel full"><div className="panel-heading"><div><span className="eyebrow">Sólo visual</span><h1>Telemetría en tiempo real</h1></div><Activity size={23} /></div><div className="live-grid">{visible.map(item => <InterfaceTelemetry key={item.name} item={item} samples={history[item.name] ?? []} />)}{!visible.length && <p className="empty">Selecciona al menos una interfaz para mostrar telemetría.</p>}</div></section>
    <section className="panel full"><div className="panel-heading"><div><span className="eyebrow">Netem activo</span><h2>Interfaces afectadas</h2></div><Waves size={22} /></div><div className="affected-strip">{affected.length ? affected.map(item => <article key={item.name} className={visibleNames.includes(item.name) ? '' : 'outside-focus'}><strong>{item.name}</strong>{!visibleNames.includes(item.name) && <small>Fuera del foco</small>}<span>{item.netem?.delay_ms ?? 0} ms latencia</span><span>{item.netem?.jitter_ms ?? 0} ms jitter</span><span>{item.netem?.loss_percent ?? 0}% pérdida</span><b>{(item.total_mbps ?? 0).toFixed(2)} Mbps</b></article>) : <p className="empty">No hay degradación aplicada.</p>}</div></section>
  </section>
}

// Renderiza los indicadores y el historial de muestras de una interfaz.
function InterfaceTelemetry({ item, samples }: { item: NetworkInterface; samples: number[] }) {
  const maximum = Math.max(1, ...samples)
  const chart = [...Array(Math.max(0, 30 - samples.length)).fill(0), ...samples]
  const netem = item.netem
  return <article className={`telemetry-card ${netem?.active ? 'degraded' : ''}`}><header><div><strong>{item.name}</strong><span>{item.state}</span></div><Gauge size={20} /></header>{netem?.active && <div className="degradation-emphasis"><b>DEGRADACIÓN ACTIVA</b><span>Latencia {netem.delay_ms} ms</span><span>Jitter {netem.jitter_ms} ms</span><span>Pérdida {netem.loss_percent}%</span></div>}<div className="bandwidth"><b>{(item.total_mbps ?? 0).toFixed(2)}</b><span>Mbps</span></div><div className="traffic-split"><span>RX {(item.rx_mbps ?? 0).toFixed(2)}</span><span>TX {(item.tx_mbps ?? 0).toFixed(2)}</span></div><div className="mini-bars" aria-label={`Historial de tráfico ${item.name}`}>{chart.map((sample, index) => <i key={index} style={{ height: `${sample ? Math.max(4, sample / maximum * 100) : 2}%` }} />)}</div><footer>{netem?.active ? 'La gráfica corresponde a un enlace bajo Netem.' : 'Enlace sin degradación'}</footer></article>
}
