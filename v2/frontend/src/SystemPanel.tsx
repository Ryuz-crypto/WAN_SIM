import { CircleDollarSign, Download, ExternalLink, GitBranch, Heart, RefreshCw, ShieldCheck } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { api } from './api'
import type { GitHubTokenStatus, ReleaseStatus } from './types'

type Props = { isAdmin: boolean; onNotice: (message: string) => void }
type ReleaseGuide = { recommended: boolean; contains: string; tradeoff: string; returnPlan: string; advantages: string }

// Selecciona la guía que corresponde a la versión y al canal de publicación.
function guideFor(version: string, stable: string): ReleaseGuide {
  const beta = version.includes('-beta.') || version.includes('-rc.') || version.includes('-prestable')
  const major = Number(version.match(/^v(\d+)/)?.[1] ?? 0)
  if (version === stable) return {
    recommended: true,
    contains: 'Canal estable validado: control plane FastAPI, ReactUI, rollback transaccional, Telegram, HTTPS, PCAP y telemetría.',
    tradeoff: 'No incorpora cambios experimentales de la siguiente beta; prioriza continuidad operativa.',
    returnPlan: 'Es el punto de retorno recomendado. Antes de cualquier cambio, WAN_SIM crea un respaldo y permite volver desde Recuperación o con wansim rollback-version.',
    advantages: 'Menor riesgo de regresión y una ruta conocida para restaurar el servicio.',
  }
  if (beta && major >= 4) return {
    recommended: false,
    contains: 'Incluye funciones de interfaz en evaluación antes de entrar al canal estable, sin cambiar el modelo de topología existente.',
    tradeoff: 'La presentación y algunos flujos de ReactUI pueden cambiar antes de la versión estable. La configuración, bots y respaldos se conservan.',
    returnPlan: `Puedes volver a ${stable || 'la última versión estable'} tras crear un respaldo. El retorno restaura la versión anterior; las funciones visuales nuevas dejarán de estar disponibles.`,
    advantages: 'Permite probar mejoras temprano manteniendo un camino explícito de recuperación.',
  }
  return {
    recommended: false,
    contains: 'Versión histórica disponible para compatibilidad con instalaciones previas.',
    tradeoff: 'No incluye las capacidades y correcciones del canal estable actual.',
    returnPlan: `Puedes regresar a ${stable || 'la versión estable disponible'} después de respaldar el host. Revisa los snapshots antes de confirmar el cambio.`,
    advantages: 'Útil para recuperar compatibilidad o comparar un comportamiento anterior.',
  }
}

// Muestra las versiones disponibles y administra las actualizaciones del host.
export function SystemPanel({ isAdmin, onNotice }: Props) {
  const [status, setStatus] = useState<ReleaseStatus | null>(null)
  const [selected, setSelected] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [busy, setBusy] = useState(false)
  const [github, setGitHub] = useState<GitHubTokenStatus | null>(null)
  const [token, setToken] = useState('')
  const guide = useMemo(() => selected && status ? guideFor(selected, status.latest_stable ?? '') : null, [selected, status])
  useEffect(() => {
    if (!isAdmin) return
    let active = true
    void api.githubTokenStatus().then(result => { if (active) setGitHub(result) }).catch(() => undefined)
    return () => { active = false }
  }, [isAdmin])
  // Guarda o elimina el token utilizado para consultar GitHub.
  const changeToken = async (remove: boolean) => {
    setBusy(true)
    setToken('')
    try {
      setGitHub(await (remove ? api.clearGitHubToken() : api.setGitHubToken(token.trim())))
      setStatus(null)
      setSelected('')
      setConfirmation('')
      onNotice(remove ? 'Token de GitHub eliminado.' : 'Token de GitHub validado y guardado.')
    } catch (error) {
      onNotice(error instanceof Error ? error.message : 'No se pudo cambiar el token de GitHub.')
    } finally { setBusy(false) }
  }
  // Consulta las versiones disponibles en el repositorio de actualizaciones.
  const check = async () => {
    setBusy(true)
    setStatus(null); setSelected(''); setConfirmation('')
    try {
      const result = await api.releases()
      if (!result.ok) throw new Error(result.error || 'No se pudo consultar GitHub.')
      setStatus(result); setSelected(result.latest_stable || result.latest || '')
      onNotice(result.update_available ? `Nueva versión disponible: ${result.latest}` : 'La instalación está al día.')
    } catch (error) { onNotice(error instanceof Error ? error.message : 'No se pudo consultar GitHub.') }
    finally { setBusy(false) }
  }
  // Solicita la actualización a la versión seleccionada.
  const update = async () => {
    if (!selected) return
    setBusy(true)
    try {
      const result = await api.updateSystem(selected, confirmation)
      onNotice(result.mode === 'dry-run' ? 'Actualización simulada. Para aplicarla desde este modo usa sudo wansim upgrade en el host.' : `Actualización programada en ${result.unit}. ReactUI se reiniciará durante el proceso.`)
      setConfirmation('')
    }
    catch (error) { onNotice(error instanceof Error ? error.message : 'No se pudo programar la actualización.') }
    finally { setBusy(false) }
  }
  return <section className="workspace system-grid">
    <section className="panel"><div className="panel-heading"><div><span className="eyebrow">Canal oficial</span><h1>Actualizaciones</h1></div><GitBranch size={23} /></div><p>Consulta las etiquetas publicadas en GitHub. La actualización crea un respaldo y utiliza el instalador transaccional del host.</p>
      {isAdmin && github && <fieldset>
        <legend>Acceso a GitHub</legend>
        <p>{github.configured ? 'Token configurado.' : 'Token sin configurar.'} Para un repositorio privado usa un token con permiso de lectura de contenido.</p>
        {github.can_set
          ? <label>Token de GitHub<input type="password" value={token} maxLength={512} autoComplete="off" onChange={event => setToken(event.target.value)} /></label>
          : <p>Para guardar un token, abre el panel por HTTPS o ejecuta <code>sudo wansim github-token set</code> en el host.</p>}
        <div className="button-row">
          {github.can_set && <button className="secondary-button" disabled={busy || !token.trim()} onClick={() => void changeToken(false)}>Guardar token</button>}
          {github.configured && <button className="secondary-button" disabled={busy} onClick={() => void changeToken(true)}>Eliminar token</button>}
        </div>
      </fieldset>}
      <button className="secondary-button" disabled={!isAdmin || busy} onClick={() => void check()}><RefreshCw size={16} />Buscar versiones</button>{status && <div className="release-status"><dl><div><dt>Instalada</dt><dd>{status.current}</dd></div><div><dt>Última disponible</dt><dd>{status.latest || '-'}</dd></div><div><dt>Última estable</dt><dd>{status.latest_stable || '-'}</dd></div></dl><section className="release-recommendation"><div><ShieldCheck size={19} /><div><span>Versión recomendable</span><strong>{status.latest_stable || 'No disponible'}</strong></div></div><p>{status.latest_stable === status.current ? 'La instalación ya está en el canal estable recomendado.' : 'Se selecciona de forma predeterminada para proteger el entorno productivo.'}</p></section><label>Versión a instalar<select value={selected} onChange={event => { setSelected(event.target.value); setConfirmation('') }}>{status.releases.map(release => <option key={release}>{release}</option>)}</select></label>{guide && <section className={`release-guide ${guide.recommended ? 'recommended' : 'evaluation'}`}><div className="release-guide-heading"><strong>{selected}</strong><span>{guide.recommended ? 'RECOMENDADA PARA PRODUCCIÓN' : 'VERSIÓN DE EVALUACIÓN / HISTÓRICA'}</span></div><dl><div><dt>Incluye</dt><dd>{guide.contains}</dd></div><div><dt>Qué cambia o se pierde</dt><dd>{guide.tradeoff}</dd></div><div><dt>Retorno seguro</dt><dd>{guide.returnPlan}</dd></div><div><dt>Ventaja de elegirla</dt><dd>{guide.advantages}</dd></div></dl></section>}<code className="confirmation-code">ACTUALIZAR {selected}</code><label>Confirmación<input value={confirmation} onChange={event => setConfirmation(event.target.value)} /></label><button className="primary-button" disabled={!isAdmin || busy || !selected || confirmation !== `ACTUALIZAR ${selected}`} onClick={() => void update()}><Download size={16} />Aplicar actualización</button></div>}</section>
    <section className="panel"><div className="panel-heading"><div><span className="eyebrow">Proyecto</span><h2>Créditos</h2></div><Heart size={22} /></div><div className="credits"><strong>Emilio Abundis</strong><a href="mailto:decameru@outlook.com">decameru@outlook.com</a><a href="https://github.com/Ryuz-crypto/WAN_SIM" target="_blank" rel="noreferrer">Repositorio oficial <ExternalLink size={14} /></a></div><div className="donation"><CircleDollarSign size={24} /><div><strong>Apoya WAN_SIM</strong><p>Tu patrocinio ayuda a mantener las pruebas, la documentación y las mejoras del simulador.</p></div><div className="donation-actions"><a className="primary-button compact" href="https://github.com/sponsors/Ryuz-crypto" target="_blank" rel="noreferrer"><Heart size={15} />Donar a WAN_SIM</a><a className="secondary-button compact" href="mailto:decameru@outlook.com?subject=Donaci%C3%B3n%20WAN_SIM">Contactar</a></div></div></section>
  </section>
}
