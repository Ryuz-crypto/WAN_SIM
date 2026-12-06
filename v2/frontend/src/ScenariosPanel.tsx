import { useEffect, useState } from 'react'
import { api } from './api'
import type { NetworkInterface, ScenarioCapabilities, ScenarioDraft, ScenarioImpairment, ScenarioPhase, ScenarioProfile, ScenarioReport, ScenarioRun } from './types'

type Props = {
  interfaces: NetworkInterface[]
  mode: string
  canOperate: boolean
  onNotice: (message: string) => void
}

const phaseFields = [
  { key: 'duration_seconds', label: 'Duración (s)', min: 1, max: 3600, step: 1 },
  { key: 'delay_ms', label: 'Latencia (ms)', min: 0, max: 60000, step: 'any' },
  { key: 'jitter_ms', label: 'Jitter (ms)', min: 0, max: 60000, step: 'any' },
  { key: 'loss_percent', label: 'Pérdida (%)', min: 0, max: 100, step: 'any' },
] as const

// Parámetros opcionales: un campo vacío se envía como null y netem no los aplica.
const optionalFields = [
  { key: 'rate_kbit', label: 'Caudal (kbit/s)', min: 8, max: 10000000, step: 1 },
  { key: 'burst_length', label: 'Ráfaga media (paquetes)', min: 1, max: 1000, step: 'any' },
] as const

const ingressFields = [
  { key: 'delay_ms', label: 'Latencia (ms)', min: 0, max: 60000, step: 'any' },
  { key: 'jitter_ms', label: 'Jitter (ms)', min: 0, max: 60000, step: 'any' },
  { key: 'loss_percent', label: 'Pérdida (%)', min: 0, max: 100, step: 'any' },
  ...optionalFields,
] as const

const emptyIngress = (): ScenarioImpairment => ({ delay_ms: 0, jitter_ms: 0, loss_percent: 0, burst_length: null, rate_kbit: null })

const isOptional = (key: string) => key === 'rate_kbit' || key === 'burst_length'

// Convierte el valor de un campo opcional respetando el vacío como "sin límite".
const optional = (value: string) => value === '' ? null : Number(value)

// Determina si la interfaz rechazará el perfil antes de iniciarlo.
function incompatibility(phases: ScenarioPhase[], caps?: ScenarioCapabilities): string {
  if (!caps) return ''
  if (caps.egress.supported === false) return caps.egress.reason ?? 'La interfaz no admite escenarios.'
  if (phases.some(phase => phase.ingress) && caps.ingress.supported === false) return `Entrada no disponible: ${caps.ingress.reason ?? 'sin soporte IFB'}`
  return ''
}

// Resume el soporte de la interfaz para mostrarlo junto al selector.
function capabilityText(caps: ScenarioCapabilities): string {
  const state = (value: boolean | null) => value === null ? 'por confirmar' : value ? 'disponible' : 'no disponible'
  return [
    `Salida: ${state(caps.egress.supported)}`,
    `Entrada (IFB): ${state(caps.ingress.supported)}`,
    `Límite de caudal: ${state(caps.rate)}`,
    `Pérdida en ráfagas: ${state(caps.burst_loss)}`,
  ].join(' · ')
}

const statusLabels: Record<ScenarioRun['status'], string> = {
  RUNNING: 'En ejecución', COMPLETED: 'Completado', CANCELLED: 'Cancelado',
  FAILED: 'Fallido', INTERRUPTED: 'Interrumpido', RECOVERY_PENDING: 'Recuperación pendiente',
}

// Crea el ejemplo de referencia y deja que el operador escoja la interfaz.
function example(): ScenarioDraft {
  return { name: 'Degradación temporal', interface: '', phases: [
    { name: 'Normal', duration_seconds: 15, delay_ms: 0, jitter_ms: 0, loss_percent: 0 },
    { name: 'Degradación', duration_seconds: 30, delay_ms: 200, jitter_ms: 0, loss_percent: 5 },
    { name: 'Recuperación', duration_seconds: 15, delay_ms: 0, jitter_ms: 0, loss_percent: 0 },
  ] }
}

// Gestiona perfiles y muestra el avance de las ejecuciones registradas por el agente.
export function ScenariosPanel({ interfaces, mode, canOperate, onNotice }: Props) {
  const [profiles, setProfiles] = useState<ScenarioProfile[]>([])
  const [runs, setRuns] = useState<ScenarioRun[]>([])
  const [draft, setDraft] = useState(example)
  const [editing, setEditing] = useState('')
  const [busy, setBusy] = useState(false)
  const [runsError, setRunsError] = useState('')
  const [report, setReport] = useState<ScenarioReport | null>(null)
  const [capabilities, setCapabilities] = useState<Record<string, ScenarioCapabilities>>({})
  const active = runs.some(run => run.status === 'RUNNING' || run.status === 'RECOVERY_PENDING')

  useEffect(() => {
    let mounted = true
    let timeout = 0
    // Espera cada respuesta antes de programar otra consulta de progreso.
    async function poll() {
      try {
        const items = await api.scenarioRuns()
        if (mounted) {
          setRuns(items)
          setRunsError('')
        }
      } catch (error) {
        if (mounted) setRunsError(String(error))
      } finally {
        if (mounted) timeout = window.setTimeout(poll, 1500)
      }
    }
    void api.scenarios().then(items => { if (mounted) setProfiles(items) }).catch(error => {
      if (mounted) onNotice(String(error))
    })
    void poll()
    return () => { mounted = false; window.clearTimeout(timeout) }
  }, [onNotice])

  // Consulta las capacidades de cada interfaz usada por el borrador o los perfiles guardados.
  useEffect(() => {
    const wanted = [...new Set([draft.interface, ...profiles.map(profile => profile.interface)].filter(Boolean))]
    let mounted = true
    for (const device of wanted) {
      void api.scenarioCapabilities(device).then(caps => {
        if (mounted) setCapabilities(previous => ({ ...previous, [device]: caps }))
      }).catch(() => undefined)
    }
    return () => { mounted = false }
  }, [draft.interface, profiles, active])

  // Cambia solo la fase editada y conserva el orden del escenario.
  function updatePhase(index: number, patch: Partial<ScenarioPhase>) {
    setDraft(current => ({ ...current, phases: current.phases.map((phase, i) => i === index ? { ...phase, ...patch } : phase) }))
  }

  // Cambia un parámetro del sentido de entrada de la fase.
  function updateIngress(index: number, patch: Partial<ScenarioImpairment>) {
    setDraft(current => ({ ...current, phases: current.phases.map((phase, i) => i === index ? { ...phase, ingress: { ...(phase.ingress ?? emptyIngress()), ...patch } } : phase) }))
  }

  // Carga una copia editable del perfil sin incluir su ID en el cuerpo de la API.
  function edit({ id, name, interface: device, phases }: ScenarioProfile) {
    setEditing(id)
    setDraft({ name, interface: device, phases })
  }

  // Persiste el perfil y actualiza la selección.
  async function save(event: React.FormEvent) {
    event.preventDefault()
    setBusy(true)
    try {
      const profile = await api.saveScenario(draft, editing || undefined)
      setProfiles(previous => [profile, ...previous.filter(item => item.id !== profile.id)])
      edit(profile)
      onNotice('Escenario guardado.')
    } catch (error) { onNotice(String(error)) }
    finally { setBusy(false) }
  }

  // Inicia o cancela una ejecución y actualiza la fila con la respuesta del agente.
  async function control(id: string, cancel: boolean) {
    setBusy(true)
    try {
      const run = await (cancel ? api.cancelScenario(id) : api.startScenario(id))
      setRuns(previous => [run, ...previous.filter(item => item.id !== run.id)])
    } catch (error) { onNotice(String(error)) }
    finally { setBusy(false) }
  }

  // Consulta el informe más reciente y mantiene el historial de ejecuciones visible.
  async function showReport(id: string) {
    try { setReport(await api.scenarioReport(id)) }
    catch (error) { onNotice(String(error)) }
  }

  // Solicita el archivo pasando por la autenticación habitual de la API.
  async function exportReport(id: string, format: 'json' | 'csv') {
    try { await api.downloadScenarioReport(id, format) }
    catch (error) { onNotice(String(error)) }
  }

  return <div className="workspace">
    <section className="panel full">
      <div className="panel-heading"><h1>Escenarios WAN</h1><span>{mode === 'host' ? 'Aplicación real' : 'Simulación'}</span></div>
      {canOperate && <form onSubmit={save}>
        <div className="button-row">
          <label>Nombre<input required maxLength={80} value={draft.name} onChange={event => setDraft({ ...draft, name: event.target.value })} /></label>
          <div><label htmlFor="scenario-interface">Interfaz</label><select id="scenario-interface" required value={draft.interface} onChange={event => setDraft({ ...draft, interface: event.target.value })}>
            <option value="">Selecciona una interfaz</option>
            {draft.interface && !interfaces.some(item => item.name === draft.interface) && <option value={draft.interface}>{draft.interface}</option>}
            {interfaces.map(item => <option key={item.name} value={item.name} disabled={mode === 'host' && (item.is_management || item.name === 'lo')}>{item.name}</option>)}
          </select></div>
        </div>
        {draft.interface && capabilities[draft.interface] && <p aria-label="Capacidades de la interfaz">
          {capabilityText(capabilities[draft.interface])}
          {capabilities[draft.interface].egress.reason && ` · ${capabilities[draft.interface].egress.reason}`}
          {capabilities[draft.interface].egress.supported && capabilities[draft.interface].ingress.reason &&
            capabilities[draft.interface].ingress.reason !== capabilities[draft.interface].egress.reason && ` · ${capabilities[draft.interface].ingress.reason}`}
        </p>}
        {incompatibility(draft.phases, capabilities[draft.interface]) && <p role="alert">{incompatibility(draft.phases, capabilities[draft.interface])}</p>}
        {draft.phases.map((phase, index) => <fieldset key={index}>
          <legend>Fase {index + 1}</legend>
          <div className="button-row">
            <label>Nombre<input required maxLength={80} value={phase.name} onChange={event => updatePhase(index, { name: event.target.value })} /></label>
            {phaseFields.map(field => <label key={field.key}>{field.label}
              <input required type="number" min={field.min} max={field.max} step={field.step} value={phase[field.key]} onChange={event => updatePhase(index, { [field.key]: Number(event.target.value) })} />
            </label>)}
            {optionalFields.map(field => <label key={field.key}>{field.label}
              <input type="number" min={field.min} max={field.max} step={field.step} placeholder="Sin límite" value={phase[field.key] ?? ''} onChange={event => updatePhase(index, { [field.key]: optional(event.target.value) })} />
            </label>)}
            <label><input type="checkbox" checked={Boolean(phase.ingress)} onChange={event => updatePhase(index, { ingress: event.target.checked ? emptyIngress() : null })} /> Degradar entrada</label>
            <button type="button" className="secondary-button compact" disabled={draft.phases.length === 1} onClick={() => setDraft({ ...draft, phases: draft.phases.filter((_, i) => i !== index) })}>Quitar fase</button>
          </div>
          {phase.ingress && <div className="button-row" aria-label={`Entrada de la fase ${index + 1}`}>
            <strong>Entrada</strong>
            {ingressFields.map(field => <label key={field.key}>{field.label}
              <input type="number" min={field.min} max={field.max} step={field.step}
                required={!isOptional(field.key)} placeholder={isOptional(field.key) ? 'Sin límite' : undefined}
                value={phase.ingress?.[field.key] ?? ''}
                onChange={event => updateIngress(index, { [field.key]: isOptional(field.key) ? optional(event.target.value) : Number(event.target.value) })} />
            </label>)}
          </div>}
        </fieldset>)}
        <div className="button-row">
          <button type="button" className="secondary-button" disabled={draft.phases.length >= 20} onClick={() => setDraft({ ...draft, phases: [...draft.phases, { ...example().phases[0], name: 'Nueva fase' }] })}>Añadir fase</button>
          <button type="submit" className="primary-button" disabled={busy}>Guardar escenario</button>
          {editing && <button type="button" className="secondary-button" onClick={() => { setEditing(''); setDraft(example()) }}>Nuevo escenario</button>}
        </div>
      </form>}
      <ul>
        {profiles.map(profile => <li key={profile.id} className="button-row">
          <strong>{profile.name}</strong> <span>{profile.interface} · {profile.phases.length} fases{profile.phases.some(phase => phase.ingress) ? ' · entrada y salida' : ''}</span>
          {canOperate && <>
            <button className="secondary-button compact" disabled={busy} onClick={() => edit(profile)}>Editar</button>
            <button className="primary-button compact" title={incompatibility(profile.phases, capabilities[profile.interface]) || undefined}
              disabled={busy || active || Boolean(runsError) || !mode || Boolean(incompatibility(profile.phases, capabilities[profile.interface]))}
              onClick={() => void control(profile.id, false)}>Iniciar</button>
            {incompatibility(profile.phases, capabilities[profile.interface]) && <span role="note">{incompatibility(profile.phases, capabilities[profile.interface])}</span>}
          </>}
        </li>)}
      </ul>
    </section>
    <section className="panel full">
      <h2>Ejecuciones</h2>
      {runsError && <p role="alert">{runsError}</p>}
      {!runs.length && !runsError && <p>Sin ejecuciones registradas.</p>}
      {runs.map(run => <article key={run.id}>
        <div className="button-row">
          <strong>{run.profile.name}</strong>
          <span>{run.profile.interface} · {statusLabels[run.status]} · {run.mode}</span>
          {run.phase_index !== null && <span>{run.profile.phases[run.phase_index]?.name}</span>}
          <button className="secondary-button compact" onClick={() => void showReport(run.id)}>Informe</button>
          {canOperate && (run.status === 'RUNNING' || run.status === 'RECOVERY_PENDING') &&
            <button className="secondary-button compact" disabled={busy} onClick={() => void control(run.id, true)}>
              {run.status === 'RUNNING' ? 'Cancelar' : 'Reintentar recuperación'}
            </button>}
        </div>
        {(run.recovery_error || run.error) && <p>{run.recovery_error || run.error}</p>}
        <time dateTime={run.created_at}>{new Date(run.created_at).toLocaleString()}</time>
      </article>)}
      {report && <section aria-label="Informe de escenario">
        <div className="button-row">
          <h3>Informe · {runs.find(run => run.id === report.run_id)?.profile.name}</h3>
          <button className="secondary-button compact" onClick={() => void showReport(report.run_id)}>Actualizar</button>
          <button className="secondary-button compact" onClick={() => void exportReport(report.run_id, 'json')}>Exportar JSON</button>
          <button className="secondary-button compact" onClick={() => void exportReport(report.run_id, 'csv')}>Exportar CSV</button>
          <button className="secondary-button compact" onClick={() => setReport(null)}>Cerrar</button>
        </div>
        <p>Resultado {report.result} · Recuperación {report.recovery_seconds?.toFixed(2) ?? report.recovery_status}{report.recovery_seconds === null ? '' : ' s'}</p>
        <div className="table-wrap"><table>
          <thead><tr><th>Fase</th><th>Muestras</th><th>RTT p95 (ms)</th><th>Pérdida ICMP (%)</th><th>Disponibilidad HTTP (%)</th></tr></thead>
          <tbody>{report.phases.map(phase => <tr key={phase.index}>
            <th scope="row">{phase.name}</th><td>{phase.samples}</td><td>{phase.rtt_p95_ms?.toFixed(2) ?? '—'}</td>
            <td>{phase.loss_percent?.toFixed(2) ?? '—'}</td><td>{phase.http_availability_percent?.toFixed(2) ?? '—'}</td>
          </tr>)}</tbody>
        </table></div>
        <p>Muestras sin fase atribuida {report.unattributed_samples}</p>
        {report.criteria.length > 0 && <ul>{report.criteria.map(item => <li key={item.criterion}>
          {item.criterion} {item.limit} · Medido {item.value?.toFixed(2) ?? '—'} · {item.passed === null ? 'Sin datos' : item.passed ? 'Cumple' : 'Incumple'}
        </li>)}</ul>}
      </section>}
    </section>
  </div>
}
