import { useEffect, useRef, useState, type CSSProperties, type SetStateAction } from 'react'
import {
  Activity, ArchiveRestore, Bot, FileDown, Gauge, GitBranch, KeyRound, LayoutDashboard, LockKeyhole, LogOut, Network, Palette, Play, RefreshCw,
  Router, ShieldCheck, Stethoscope, Trash2, UserCog, Workflow,
} from 'lucide-react'
import { api, configureApiKey, configureSessionToken } from './api'
import { AccessControl } from './AccessControl'
import { ConfigurationWizard } from './ConfigurationWizard'
import { DoctorPanel } from './DoctorPanel'
import { RecoveryCenter } from './RecoveryCenter'
import { AuditPanel } from './AuditPanel'
import { CurrentConfiguration } from './CurrentConfiguration'
import { OperationsPanel } from './OperationsPanel'
import { ScenariosPanel } from './ScenariosPanel'
import { SystemPanel } from './SystemPanel'
import { TlsPanel } from './TlsPanel'
import { AppearancePanel } from './AppearancePanel'
import { CapturePanel } from './CapturePanel'
import { LiveVisualization } from './LiveVisualization'
import { TelegramPanel } from './TelegramPanel'
import { initialLocale, usePageTranslation, type Locale } from './i18n'
import type { AppearanceSettings, Config, ConfigPayload, Configuration, Deployment, Identity, L3Link, Overview, PlanReview, TelegramBot } from './types'

// Construye un enlace WAN/LAN editable con los valores iniciales del asistente.
const emptyLink = (): L3Link => ({ wan: '', lan: '', lanMode: 'vlan', vlans: 1, startVlan: 100, baseOctet: 10, wanMode: 'dhcp', wanCidr: '', wanGateway: '' })
// Prepara una topología inicial para el editor.
const initialConfig = (): Config => ({ topology: 'nat', dhcpEnabled: true, l3: { segment: '10.254', links: [emptyLink()] }, bridge: { pairs: [{ input: '', output: '' }] } })
// Copia la configuración guardada y completa las secciones que necesita el formulario.
const editableConfig = (value: Config): Config => ({ ...initialConfig(), ...structuredClone(value), l3: value.l3 ?? initialConfig().l3, bridge: value.bridge ?? initialConfig().bridge })
const defaultAppearance: AppearanceSettings = { primary: '#01a982', secondary: '#00c8ff', header: '#073b4c', background: '#f3f7f8', surface: '#ffffff', text: '#102f3b', icon: 'router', font: 'system', panel_name: 'RYUZ WAN SIM - Panel de Control', login_message: 'Administra y observa tu laboratorio WAN de forma segura.', brand_image: '' }
const brandIcons = { router: Router, network: Network, gauge: Gauge, workflow: Workflow }
const fontStacks = {
  system: 'Inter, ui-sans-serif, system-ui, sans-serif', humanist: 'Trebuchet MS, Segoe UI, sans-serif',
  technical: 'Arial, Helvetica, sans-serif', mono: 'Consolas, Liberation Mono, monospace',
}

// Selecciona la sección de topología que debe enviarse a la API.
function configPayload(config: Config): ConfigPayload {
  const { l3, bridge, ...rest } = config
  return config.topology === 'nat' ? { ...rest, l3 } : { ...rest, bridge }
}

// Limpia los datos de autenticación que la aplicación guarda en el navegador.
function clearSessionStorage() {
  window.sessionStorage.removeItem('wansim-session-token')
  window.localStorage.removeItem('wansim-remember-session')
}

// Coordina la sesión, la navegación y la edición y el despliegue de topologías.
function App() {
  const appRef = useRef<HTMLElement>(null)
  const [locale, setLocale] = useState<Locale>(initialLocale)
  const [apiKey, setApiKey] = useState(() => window.sessionStorage.getItem('wansim-api-key') ?? '')
  const [sessionToken, setSessionToken] = useState(() => window.sessionStorage.getItem('wansim-session-token') ?? '')
  const [rememberedSession, setRememberedSession] = useState(() => window.localStorage.getItem('wansim-remember-session') === '1')
  const [identity, setIdentity] = useState<Identity | null>(null)
  const [authMethod, setAuthMethod] = useState<'user' | 'key'>('user')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [apiKeyDraft, setApiKeyDraft] = useState('')
  const [rememberMe, setRememberMe] = useState(false)
  const [tab, setTab] = useState<'configure' | 'current' | 'operations' | 'scenarios' | 'realtime' | 'captures' | 'recovery' | 'doctor' | 'telegram' | 'audit' | 'access' | 'system' | 'tls' | 'appearance'>('configure')
  const [config, setConfig] = useState<Config>(initialConfig)
  const [name, setName] = useState('Topología RYUZ WAN SIM 4.2')
  const [configuration, setConfiguration] = useState<Configuration | null>(null)
  const [review, setReview] = useState<PlanReview | null>(null)
  const [overview, setOverview] = useState<Overview | null>(null)
  const [deployments, setDeployments] = useState<Deployment[]>([])
  const [configurations, setConfigurations] = useState<Configuration[]>([])
  const [health, setHealth] = useState<{ version: string; execution_mode: string; users_configured: boolean } | null>(null)
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [bots, setBots] = useState<TelegramBot[]>([])
  const [purgeTarget, setPurgeTarget] = useState<Configuration | null>(null)
  const [purgeConfirmation, setPurgeConfirmation] = useState('')
  const [confirmDeployment, setConfirmDeployment] = useState(false)
  const [confirmationText, setConfirmationText] = useState('')
  const [managementConfirmationText, setManagementConfirmationText] = useState('')
  const [appearance, setAppearance] = useState<AppearanceSettings>(defaultAppearance)
  usePageTranslation(appRef, locale)

  const interfaces = overview?.interfaces ?? []
  const authenticated = Boolean(apiKey || sessionToken || rememberedSession)
  const canOperate = identity?.role === 'operator' || identity?.role === 'admin'
  const isAdmin = identity?.role === 'admin'
  // Actualiza desde la API el estado que comparten las vistas del panel.
  const refresh = async () => {
    try {
      const [nextOverview, nextDeployments, nextHealth, nextBots, nextConfigurations, nextAppearance] = await Promise.all([api.overview(), api.deployments(), api.health(), api.bots(), api.configurations(), api.appearance()])
      setOverview(nextOverview); setDeployments(nextDeployments); setHealth(nextHealth); setBots(nextBots); setConfigurations(nextConfigurations); setAppearance(nextAppearance)
    } catch (error) { setNotice(error instanceof Error ? error.message : 'No se pudo consultar el plano de control.') }
  }
  useEffect(() => {
    void api.appearance().then(setAppearance).catch(() => undefined)
  }, [])
  useEffect(() => {
    if (authenticated) return
    void api.health().then(nextHealth => { setHealth(nextHealth); if (!nextHealth.users_configured) setAuthMethod('key') }).catch(() => undefined)
  }, [authenticated])
  useEffect(() => {
    if (!authenticated) return
    if (sessionToken) configureSessionToken(sessionToken)
    else configureApiKey(apiKey)
    void api.me().then(nextIdentity => { setIdentity(nextIdentity); return refresh() }).catch(error => {
      window.sessionStorage.removeItem('wansim-api-key')
      clearSessionStorage()
      configureApiKey(''); configureSessionToken('')
      setApiKey(''); setSessionToken(''); setRememberedSession(false); setIdentity(null)
      setNotice(error instanceof Error ? `${error.message} Inicia sesión nuevamente.` : 'La sesión terminó. Inicia sesión nuevamente.')
    })
    const id = window.setInterval(() => void refresh(), 15000)
    return () => window.clearInterval(id)
  }, [apiKey, sessionToken, rememberedSession])

  // Comprueba la clave de operador e inicia el acceso al panel.
  const authenticateKey = async () => {
    const key = apiKeyDraft.trim()
    if (!key) { setNotice('Ingresa la clave de operador.'); return }
    configureApiKey(key)
    try {
      const nextIdentity = await api.me()
      window.sessionStorage.setItem('wansim-api-key', key)
      clearSessionStorage()
      setIdentity(nextIdentity); setSessionToken(''); setRememberedSession(false); setApiKey(key); setApiKeyDraft(''); setNotice('')
    } catch (error) { configureApiKey(''); setNotice(error instanceof Error ? error.message : 'Clave inválida.') }
  }
  // Abre una sesión con las credenciales y la preferencia de persistencia del formulario.
  const authenticateUser = async () => {
    if (!username || password.length < 12) { setNotice('Indica usuario y contraseña válida.'); return }
    try {
      const result = await api.login(username, password, rememberMe)
      const token = result.remember ? '' : result.token
      configureApiKey('')
      configureSessionToken(token)
      clearSessionStorage()
      if (result.remember) window.localStorage.setItem('wansim-remember-session', '1')
      else window.sessionStorage.setItem('wansim-session-token', token)
      window.sessionStorage.removeItem('wansim-api-key')
      setSessionToken(token); setRememberedSession(result.remember); setApiKey(''); setIdentity({ ...result.user, auth: 'session', expires_at: result.expires_at }); setPassword(''); setNotice('')
    } catch (error) { setNotice(error instanceof Error ? error.message : 'No se pudo iniciar sesión.') }
  }
  // Cierra la sesión identificada por la credencial actual.
  const logout = () => {
    if (sessionToken || rememberedSession) void api.logout().catch(() => undefined)
    window.sessionStorage.removeItem('wansim-api-key')
    clearSessionStorage()
    configureApiKey(''); configureSessionToken('')
    setApiKey(''); setSessionToken(''); setRememberedSession(false); setIdentity(null)
    setOverview(null); setDeployments([]); setBots([]); setNotice('')
  }

  // Actualiza la topología editable e invalida la revisión del plan anterior.
  const changeConfig = (next: SetStateAction<Config>) => {
    setConfig(current => typeof next === 'function' ? next(current) : next)
    setConfiguration(null); setReview(null)
  }
  // Actualiza el nombre del borrador e invalida la revisión anterior.
  const changeName = (value: string) => { setName(value); setConfiguration(null); setReview(null) }
  // Restablece el formulario a su configuración inicial.
  const resetConfig = () => { changeConfig(initialConfig()); setName('Topología RYUZ WAN SIM 4.2') }
  // Carga una configuración guardada en el editor.
  const editConfiguration = (item: Configuration) => {
    setName(`${item.name} (modificada)`); setConfig(editableConfig(item.config)); setConfiguration(null); setReview(null); setTab('configure'); setNotice('Configuración cargada como borrador. Revísala antes de desplegar.')
  }
  // Actualiza la visibilidad de la configuración elegida en el historial.
  const hideConfiguration = async (item: Configuration, hidden: boolean) => {
    try { await api.setConfigurationHidden(item.id, hidden); setNotice(hidden ? `Configuración ${item.name} ocultada.` : `Configuración ${item.name} visible nuevamente.`); await refresh() }
    catch (error) { setNotice(error instanceof Error ? error.message : 'No se pudo cambiar la visibilidad.') }
  }
  // Elimina la configuración inactiva seleccionada.
  const deleteConfiguration = async (item: Configuration) => {
    if (!window.confirm(`Eliminar permanentemente la configuración ${item.name}?`)) return
    try { await api.deleteConfiguration(item.id); setNotice(`Configuración ${item.name} eliminada.`); await refresh() }
    catch (error) {
      const message = error instanceof Error ? error.message : 'No se pudo eliminar la configuración.'
      if (message.includes('despliegues o snapshots')) { setPurgeTarget(item); setPurgeConfirmation(''); setNotice('La configuración tiene historial. Confirma la purga si también deseas eliminar sus despliegues y snapshots.') }
      else setNotice(message)
    }
  }
  // Elimina una configuración inactiva y su historial de recuperación.
  const purgeConfiguration = async () => {
    if (!purgeTarget) return
    try { const result = await api.purgeConfiguration(purgeTarget.id, purgeConfirmation); setNotice(`Configuración purgada con ${result.deployments} despliegue(s) y ${result.snapshots} snapshot(s).`); setPurgeTarget(null); setPurgeConfirmation(''); await refresh() }
    catch (error) { setNotice(error instanceof Error ? error.message : 'No se pudo purgar la configuración.') }
  }
  // Prepara el plan de cambios para la configuración seleccionada.
  const createPlan = async () => {
    const missing = config.topology === 'nat'
      ? config.l3.links.flatMap(link => [['WAN', link.wan], ['LAN', link.lan]] as const)
      : config.bridge.pairs.flatMap(pair => [['entrada', pair.input], ['salida', pair.output]] as const)
    const pending = missing.filter(([, value]) => !value)
    if (pending.length) {
      setConfiguration(null); setReview(null)
      setNotice(`Selecciona la interfaz ${pending.map(([label]) => label).join(', ')} en el paso Interfaces antes de revisar.`)
      return
    }
    setBusy(true); setNotice('')
    try {
      const created = await api.createConfig(name, configPayload(config))
      const response = await api.plan(created.id)
      setConfiguration(created); setReview(response)
      setNotice(response.preflight.can_apply ? 'Revisión completada. El cambio está listo para desplegar.' : 'La revisión encontró errores que deben corregirse.')
    } catch (error) { setNotice(error instanceof Error ? error.message : 'No se pudo validar la configuración.') }
    finally { setBusy(false) }
  }
  // Inicia el despliegue de la configuración elegida.
  const deploy = async (confirmation?: string, managementConfirmation?: string) => {
    if (!configuration) return
    setBusy(true); setNotice('')
    let awaitingConnectivityConfirmation = false
    try {
      let result = await api.deploy(configuration.id, true, confirmation, managementConfirmation)
      if (result.status === 'AWAITING_CONFIRMATION') {
        awaitingConnectivityConfirmation = true
        await api.health()
        result = await api.confirmDeployment(result.id)
      }
      setDeployments(value => [result, ...value]); setNotice(result.status === 'APPLIED' ? 'Despliegue aplicado y conectividad confirmada.' : `Despliegue ${result.status.toLowerCase()}.`)
      setConfirmDeployment(false); setConfirmationText(''); setManagementConfirmationText(''); await refresh()
    }
    catch (error) {
      setConfirmDeployment(false)
      const detail = error instanceof Error ? error.message : 'error desconocido'
      setNotice(awaitingConnectivityConfirmation
        ? `No se confirmó la conectividad administrativa. El watchdog revertirá el cambio automáticamente: ${detail}`
        : error instanceof TypeError || error instanceof DOMException
          ? 'Se perdió la respuesta del despliegue. El cambio pudo haberse aplicado; revisa el historial o ejecuta sudo wansim doctor antes de volver a enviarlo.'
          : detail)
    }
    finally { setBusy(false) }
  }
  // Determina qué confirmación debe solicitarse antes del despliegue.
  const requestDeployment = () => {
    if (!configuration) return
    if (health?.execution_mode === 'host') { setConfirmationText(''); setManagementConfirmationText(''); setConfirmDeployment(true); return }
    void deploy()
  }
  // Revierte el despliegue al estado guardado antes de aplicarlo.
  const rollback = async (id: string) => {
    setBusy(true)
    try { const result = await api.rollback(id); setDeployments(value => value.map(item => item.id === id ? result : item)); setNotice('Rollback registrado.'); await refresh() }
    catch (error) { setNotice(error instanceof Error ? error.message : 'No se pudo ejecutar rollback.') }
    finally { setBusy(false) }
  }
  const BrandIcon = brandIcons[appearance.icon]
  const themeStyle = { '--green': appearance.primary, '--cyan': appearance.secondary, '--brand-header': appearance.header, '--page-bg': appearance.background, '--surface': appearance.surface, '--text': appearance.text, '--app-font': fontStacks[appearance.font] } as CSSProperties
  return <main ref={appRef} className="app-shell" style={themeStyle}>
    <header className="topbar"><div className="brand">{appearance.brand_image ? <img src={appearance.brand_image} alt="Marca del panel" /> : <BrandIcon size={28} />}<div><strong>{appearance.panel_name}</strong><span>Powered by 200BN · Emilio Abundis</span></div></div><div className="topbar-actions"><label className="language-picker"><span>Idioma</span><select aria-label="Idioma" value={locale} onChange={event => setLocale(event.target.value as Locale)}><option value="es">Español</option><option value="en">English</option><option value="pt">Português</option></select></label>{identity && <span className="identity-badge" title={identity.expires_at ? `Sesión hasta ${new Date(identity.expires_at).toLocaleString()}` : undefined}><strong>{identity.username}</strong>{identity.role}{identity.expires_at ? <small>hasta {new Date(identity.expires_at).toLocaleDateString()}</small> : null}</span>}<span className={`mode ${health?.execution_mode === 'host' ? 'host' : ''}`}><ShieldCheck size={15} />{authenticated ? health?.execution_mode ?? 'conectando' : 'protegido'}</span><span className="version">{health?.version ?? '5.0.1-rc.3'}</span>{authenticated && <><button className="icon-button" onClick={() => void refresh()} title="Actualizar estado"><RefreshCw size={18} /></button><button className="icon-button" onClick={logout} title="Cerrar sesión"><LogOut size={18} /></button></>}</div></header>
    {!authenticated && <section className="workspace"><section className="panel auth-panel"><div className="panel-heading"><div><span className="eyebrow">Acceso seguro</span><h1>Plano de control protegido</h1></div><KeyRound size={23} /></div><p className="login-message">{appearance.login_message}</p><div className="segmented"><button className={authMethod === 'user' ? 'selected' : ''} onClick={() => setAuthMethod('user')}>Usuario</button><button className={authMethod === 'key' ? 'selected' : ''} onClick={() => setAuthMethod('key')}>Clave heredada</button></div>{authMethod === 'user' ? <><label>Usuario<input autoComplete="username" value={username} onChange={event => setUsername(event.target.value)} /></label><label>Contraseña<input type="password" autoComplete="current-password" value={password} onChange={event => setPassword(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') void authenticateUser() }} /></label><label className="remember-me"><input type="checkbox" checked={rememberMe} onChange={event => setRememberMe(event.target.checked)} />Recordar sesión</label><div className="button-row"><button className="primary-button" onClick={() => void authenticateUser()}><KeyRound size={17} />Iniciar sesión</button></div></> : <><label>Clave API de instalación<input type="password" autoComplete="current-password" value={apiKeyDraft} onChange={event => setApiKeyDraft(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') void authenticateKey() }} /></label><p className="auth-help">Utilízala para crear el primer administrador y migra después a sesiones personales.</p><div className="button-row"><button className="primary-button" onClick={() => void authenticateKey()}><KeyRound size={17} />Ingresar con clave</button></div></>}</section></section>}
    {authenticated && identity && <>
    <nav className="nav-tabs" aria-label="Navegación principal">
      <button className={tab === 'configure' ? 'selected' : ''} onClick={() => setTab('configure')}><Workflow size={17} />Configurar</button>
      <button className={tab === 'current' ? 'selected' : ''} onClick={() => setTab('current')}><Network size={17} />Topología</button>
      <button className={tab === 'operations' ? 'selected' : ''} onClick={() => setTab('operations')}><LayoutDashboard size={17} />Operación</button>
      <button className={tab === 'scenarios' ? 'selected' : ''} onClick={() => setTab('scenarios')}>Escenarios</button>
      <button className={tab === 'realtime' ? 'selected' : ''} onClick={() => setTab('realtime')}><Activity size={17} />Tiempo real</button>
      <button className={tab === 'captures' ? 'selected' : ''} onClick={() => setTab('captures')}><FileDown size={17} />PCAP</button>
      <button className={tab === 'recovery' ? 'selected' : ''} onClick={() => setTab('recovery')}><ArchiveRestore size={17} />Recuperación</button>
      <button className={tab === 'doctor' ? 'selected' : ''} onClick={() => setTab('doctor')}><Stethoscope size={17} />Doctor</button>
      <button className={tab === 'telegram' ? 'selected' : ''} onClick={() => setTab('telegram')}><Bot size={17} />Telegram</button>
      <button className={tab === 'audit' ? 'selected' : ''} onClick={() => setTab('audit')}><GitBranch size={17} />Cambios</button>
      <button className={tab === 'access' ? 'selected' : ''} onClick={() => setTab('access')}><UserCog size={17} />Acceso</button>
      {isAdmin && <button className={tab === 'system' ? 'selected' : ''} onClick={() => setTab('system')}><GitBranch size={17} />Sistema</button>}
      {isAdmin && <button className={tab === 'tls' ? 'selected' : ''} onClick={() => setTab('tls')}><LockKeyhole size={17} />HTTPS</button>}
      {isAdmin && <button className={tab === 'appearance' ? 'selected' : ''} onClick={() => setTab('appearance')}><Palette size={17} />Apariencia</button>}
    </nav>
    {notice && <div className="notice">{notice}</div>}

    {tab === 'configure' && <ConfigurationWizard
      name={name} config={config} interfaces={interfaces} configuration={configuration} review={review} busy={busy}
      canOperate={canOperate}
      configurations={configurations} onLoadConfiguration={editConfiguration} onHideConfiguration={(item, hidden) => void hideConfiguration(item, hidden)}
      onDeleteConfiguration={item => void deleteConfiguration(item)} canDeleteConfigurations={isAdmin}
      setName={changeName} setConfig={changeConfig} onReview={() => void createPlan()} onDeploy={requestDeployment} onReset={resetConfig}
    />}

    {tab === 'current' && <CurrentConfiguration configurations={configurations} onEdit={editConfiguration} />}

    {tab === 'recovery' && <RecoveryCenter role={identity.role} onNotice={setNotice} onChanged={() => void refresh()} />}
    {tab === 'doctor' && <DoctorPanel role={identity.role} onNotice={setNotice} onChanged={() => void refresh()} />}
    {tab === 'access' && <AccessControl identity={identity} onNotice={setNotice} onLogout={logout} />}

    {tab === 'operations' && <OperationsPanel overview={overview} canOperate={canOperate} isAdmin={isAdmin} onNotice={setNotice} onRefresh={refresh} />}
    {tab === 'scenarios' && <ScenariosPanel interfaces={overview?.interfaces ?? []} mode={overview?.execution_mode ?? ''} canOperate={canOperate} onNotice={setNotice} />}
    {tab === 'realtime' && <LiveVisualization overview={overview} onOverview={setOverview} onNotice={setNotice} />}
    {tab === 'captures' && <CapturePanel interfaces={interfaces} canOperate={canOperate} isAdmin={isAdmin} onNotice={setNotice} />}

    {tab === 'telegram' && <TelegramPanel bots={bots} isAdmin={isAdmin} canOperate={canOperate} onNotice={setNotice} onRefresh={refresh} />}

    {tab === 'audit' && <AuditPanel deployments={deployments} canOperate={canOperate} busy={busy} onRollback={id => void rollback(id)} onNotice={setNotice} />}
    {tab === 'system' && <SystemPanel isAdmin={isAdmin} onNotice={setNotice} />}
    {tab === 'tls' && <TlsPanel onNotice={setNotice} />}
    {tab === 'appearance' && <AppearancePanel value={appearance} onChange={setAppearance} onNotice={setNotice} />}
    {purgeTarget && <div className="modal-backdrop" role="dialog" aria-modal="true"><section className="modal-panel"><div className="panel-heading"><div><span className="eyebrow">Borrado irreversible</span><h2>Purgar configuración e historial</h2></div><Trash2 size={23} /></div><p>Se eliminarán la configuración <strong>{purgeTarget.name}</strong>, sus despliegues y sus snapshots. La auditoría administrativa permanecerá.</p><code className="confirmation-code">PURGAR {purgeTarget.id}</code><label>Confirmación exacta<input autoFocus value={purgeConfirmation} onChange={event => setPurgeConfirmation(event.target.value)} /></label><div className="button-row"><button className="secondary-button" onClick={() => { setPurgeTarget(null); setPurgeConfirmation('') }}>Cancelar</button><button className="danger-button" disabled={purgeConfirmation !== `PURGAR ${purgeTarget.id}`} onClick={() => void purgeConfiguration()}><Trash2 size={16} />Purgar</button></div></section></div>}
    {confirmDeployment && configuration && <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="deployment-confirm-title"><section className="modal-panel"><div className="panel-heading"><div><span className="eyebrow">Modo host</span><h2 id="deployment-confirm-title">Confirmar cambios reales</h2></div><ShieldCheck size={23} /></div><p>Se aplicarán las acciones revisadas al host.</p><code className="confirmation-code">APLICAR {configuration.id}</code><label>Confirmación del cambio<input autoFocus value={confirmationText} onChange={event => setConfirmationText(event.target.value)} /></label>{review?.management_confirmation_phrase && <div className="management-confirmation"><p>La selección incluye la ruta de administración. El sistema hará rollback si ReactUI no confirma conectividad después de aplicar.</p><code className="confirmation-code">{review.management_confirmation_phrase}</code><label>Confirmación de riesgo<input value={managementConfirmationText} onChange={event => setManagementConfirmationText(event.target.value)} /></label></div>}<div className="button-row"><button className="secondary-button" onClick={() => { setConfirmDeployment(false); setConfirmationText(''); setManagementConfirmationText('') }}>Cancelar</button><button className="primary-button" disabled={busy || confirmationText !== `APLICAR ${configuration.id}` || Boolean(review?.management_confirmation_phrase && managementConfirmationText !== review.management_confirmation_phrase)} onClick={() => void deploy(confirmationText, managementConfirmationText)}><Play size={17} />Aplicar cambios</button></div></section></div>}
    </>}
    <footer className="powered-footer">Powered by 200BN · Emilio Abundis</footer>
  </main>
}

export default App
