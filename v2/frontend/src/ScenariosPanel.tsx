import { useEffect, useState } from 'react'
import { api } from './api'
import type { NetworkInterface, ScenarioDraft, ScenarioPhase, ScenarioProfile, ScenarioReport, ScenarioRun } from './types'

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

  // Cambia solo la fase editada y conserva el orden del escenario.
  function updatePhase(index: number, patch: Partial<ScenarioPhase>) {
    setDraft(current => ({ ...current, phases: current.phases.map((phase, i) => i === index ? { ...phase, ...patch } : phase) }))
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
        {draft.phases.map((phase, index) => <fieldset key={index}>
          <legend>Fase {index + 1}</legend>
          <div className="button-row">
            <label>Nombre<input required maxLength={80} value={phase.name} onChange={event => updatePhase(index, { name: event.target.value })} /></label>
            {phaseFields.map(field => <label key={field.key}>{field.label}
              <input required type="number" min={field.min} max={field.max} step={field.step} value={phase[field.key]} onChange={event => updatePhase(index, { [field.key]: Number(event.target.value) })} />
            </label>)}
            <button type="button" className="secondary-button compact" disabled={draft.phases.length === 1} onClick={() => setDraft({ ...draft, phases: draft.phases.filter((_, i) => i !== index) })}>Quitar fase</button>
          </div>
        </fieldset>)}
        <div className="button-row">
          <button type="button" className="secondary-button" disabled={draft.phases.length >= 20} onClick={() => setDraft({ ...draft, phases: [...draft.phases, { ...example().phases[0], name: 'Nueva fase' }] })}>Añadir fase</button>
          <button type="submit" className="primary-button" disabled={busy}>Guardar escenario</button>
          {editing && <button type="button" className="secondary-button" onClick={() => { setEditing(''); setDraft(example()) }}>Nuevo escenario</button>}
        </div>
      </form>}
      <ul>
        {profiles.map(profile => <li key={profile.id} className="button-row">
          <strong>{profile.name}</strong> <span>{profile.interface} · {profile.phases.length} fases</span>
          {canOperate && <>
            <button className="secondary-button compact" disabled={busy} onClick={() => edit(profile)}>Editar</button>
            <button className="primary-button compact" disabled={busy || active || Boolean(runsError) || !mode} onClick={() => void control(profile.id, false)}>Iniciar</button>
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
