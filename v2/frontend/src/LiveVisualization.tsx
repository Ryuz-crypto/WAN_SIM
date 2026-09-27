import { Activity, Gauge, Radio, Waves } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { api } from './api'
import type { NetworkInterface, Overview } from './types'

type Props = { overview: Overview | null; onOverview: (value: Overview) => void; onNotice: (message: string) => void }
type Samples = Record<string, number[]>

export function LiveVisualization({ overview, onOverview, onNotice }: Props) {
  const [history, setHistory] = useState<Samples>({})
  const interfaces = overview?.interfaces ?? []
  useEffect(() => {
    let active = true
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
  const affected = useMemo(() => interfaces.filter(item => item.netem?.active), [interfaces])
  const aggregate = interfaces.reduce((total, item) => total + (item.total_mbps ?? 0), 0)
  return <section className="workspace realtime-layout">
    <section className="metric-strip"><div><span>Actualización</span><strong><Radio size={16} />2 s</strong></div><div><span>Tráfico agregado</span><strong>{aggregate.toFixed(2)} Mbps</strong></div><div><span>Enlaces degradados</span><strong>{affected.length}</strong></div><div><span>Interfaces visibles</span><strong>{interfaces.length}</strong></div></section>
    <section className="panel full"><div className="panel-heading"><div><span className="eyebrow">Sólo visual</span><h1>Telemetría en tiempo real</h1></div><Activity size={23} /></div><div className="live-grid">{interfaces.map(item => <InterfaceTelemetry key={item.name} item={item} samples={history[item.name] ?? []} />)}{!interfaces.length && <p className="empty">Esperando telemetría del agente.</p>}</div></section>
    <section className="panel full"><div className="panel-heading"><div><span className="eyebrow">Netem activo</span><h2>Interfaces afectadas</h2></div><Waves size={22} /></div><div className="affected-strip">{affected.length ? affected.map(item => <article key={item.name}><strong>{item.name}</strong><span>{item.netem?.delay_ms ?? 0} ms latencia</span><span>{item.netem?.jitter_ms ?? 0} ms jitter</span><span>{item.netem?.loss_percent ?? 0}% pérdida</span><b>{(item.total_mbps ?? 0).toFixed(2)} Mbps</b></article>) : <p className="empty">No hay degradación aplicada.</p>}</div></section>
  </section>
}

function InterfaceTelemetry({ item, samples }: { item: NetworkInterface; samples: number[] }) {
  const maximum = Math.max(1, ...samples)
  const chart = [...Array(Math.max(0, 30 - samples.length)).fill(0), ...samples]
  return <article className={`telemetry-card ${item.netem?.active ? 'degraded' : ''}`}><header><div><strong>{item.name}</strong><span>{item.state}</span></div><Gauge size={20} /></header><div className="bandwidth"><b>{(item.total_mbps ?? 0).toFixed(2)}</b><span>Mbps</span></div><div className="traffic-split"><span>RX {(item.rx_mbps ?? 0).toFixed(2)}</span><span>TX {(item.tx_mbps ?? 0).toFixed(2)}</span></div><div className="mini-bars" aria-label={`Historial de tráfico ${item.name}`}>{chart.map((sample, index) => <i key={index} style={{ height: `${sample ? Math.max(4, sample / maximum * 100) : 2}%` }} />)}</div><footer>{item.netem?.active ? `${item.netem.delay_ms} ms · ${item.netem.jitter_ms} ms · ${item.netem.loss_percent}% loss` : 'Enlace sin degradación'}</footer></article>
}
