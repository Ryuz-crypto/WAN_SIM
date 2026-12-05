import type {
  AppearanceSettings, AuditEvent, ConfigPayload, Configuration, Deployment, DoctorReport, GitHubTokenStatus, Identity, Overview, PacketCapture, PlanReview, ReleaseStatus, TlsStatus,
  HostBackup, RecoverySnapshot, ScenarioCapabilities, ScenarioDraft, ScenarioProfile, ScenarioReport, ScenarioRun, TelegramBot, TelegramBotCreated, TelegramDiscovery, TelegramPermission, User, UserRole,
} from './types'

let operatorKey = ''
let sessionToken = ''

// Selecciona la autenticación con clave de operador para las próximas peticiones.
export function configureApiKey(value: string) {
  operatorKey = value
  if (value) sessionToken = ''
}

// Selecciona el token de sesión para las próximas peticiones.
export function configureSessionToken(value: string) {
  sessionToken = value
  if (value) operatorKey = ''
}

// Construye los encabezados de autenticación según la credencial disponible.
function authHeaders(): Record<string, string> {
  if (operatorKey) return { 'X-WAN-SIM-API-Key': operatorKey }
  if (sessionToken) return { Authorization: `Bearer ${sessionToken}` }
  return { 'X-WAN-SIM-Session': 'cookie' }
}

// Envía una petición a la API, interpreta los errores y decodifica la respuesta.
async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const signal = init?.signal ?? (init?.method ? undefined : AbortSignal.timeout(30000))
  const response = await fetch(url, { signal, headers: {
    'Content-Type': 'application/json',
    ...authHeaders(),
  }, ...init })
  if (!response.ok) {
    const payload = await response.json().catch(() => ({})) as { detail?: string | Array<{ msg?: string; loc?: Array<string | number> }> }
    const detail = Array.isArray(payload.detail)
      ? payload.detail.map(item => {
          const field = item.loc?.slice(1).join('.') ?? 'configuración'
          if (item.msg?.includes('String should have at least 1 character')) return `${field}: selecciona una interfaz válida`
          return `${field}: ${item.msg ?? 'valor inválido'}`
        }).join(' · ')
      : payload.detail
    throw new Error(detail ?? `HTTP ${response.status}`)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

// Descarga el archivo devuelto por la API y utiliza su nombre de respuesta.
async function download(url: string): Promise<void> {
  const response = await fetch(url, { headers: authHeaders() })
  if (!response.ok) throw new Error((await response.json().catch(() => ({})) as { detail?: string }).detail ?? `HTTP ${response.status}`)
  const blob = await response.blob()
  const disposition = response.headers.get('Content-Disposition') ?? ''
  const name = disposition.match(/filename="([^"]+)"/)?.[1] ?? 'wansim-capture.pcap'
  const anchor = document.createElement('a'); anchor.href = URL.createObjectURL(blob); anchor.download = name; anchor.click()
  window.setTimeout(() => URL.revokeObjectURL(anchor.href), 1000)
}

export const api = {
  // Informa de la disponibilidad del servicio y su modo de ejecución.
  health: () => request<{ ok: boolean; version: string; execution_mode: string; users_configured: boolean }>('/health'),
  // Comprueba las credenciales e inicia una sesión para el usuario.
  login: (username: string, password: string, remember = false) => request<{ token: string; expires_at: string; remember: boolean; user: User }>('/api/v2/auth/login', { method: 'POST', body: JSON.stringify({ username, password, remember }) }),
  // Cierra la sesión identificada por la credencial actual.
  logout: () => request<{ ok: boolean }>('/api/v2/auth/logout', { method: 'POST' }),
  // Obtiene la identidad y el rol asociados a la sesión.
  me: () => request<Identity>('/api/v2/auth/me'),
  // Enumera las cuentas de usuario visibles para administración.
  users: () => request<User[]>('/api/v2/auth/users'),
  // Registra una cuenta de usuario con su rol y credenciales.
  createUser: (payload: { username: string; password: string; role: UserRole }) => request<User>('/api/v2/auth/users', { method: 'POST', body: JSON.stringify(payload) }),
  // Actualiza los atributos de acceso de la cuenta seleccionada.
  updateUser: (id: string, payload: { role?: UserRole; enabled?: boolean; password?: string }) => request<User>(`/api/v2/auth/users/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  // Elimina la cuenta seleccionada y revoca sus sesiones.
  deleteUser: (id: string) => request<{ ok: boolean }>(`/api/v2/auth/users/${id}`, { method: 'DELETE' }),
  // Verifica la contraseña actual y la sustituye por la nueva.
  changePassword: (currentPassword: string, newPassword: string) => request<{ ok: boolean; reauthenticate: boolean }>('/api/v2/auth/password', { method: 'POST', body: JSON.stringify({ currentPassword, newPassword }) }),
  // Reúne los indicadores de red y servicios que muestra el panel de operaciones.
  overview: () => request<Overview>('/api/v2/operations/overview'),
  // Aplica la operación solicitada a la interfaz indicada.
  interfaceAction: (interfaceName: string, action: 'up' | 'down' | 'restart') => request(`/api/v2/operations/interfaces/action`, { method: 'POST', body: JSON.stringify({ interface: interfaceName, action }) }),
  // Comprueba los componentes de WAN_SIM y reúne sus diagnósticos.
  doctor: () => request<DoctorReport>('/api/v2/operations/doctor'),
  // Guarda la topología recibida como un nuevo borrador.
  createConfig: (name: string, config: ConfigPayload) => request<Configuration>('/api/v2/configurations', { method: 'POST', body: JSON.stringify({ name, config }) }),
  // Enumera las configuraciones guardadas para el operador.
  configurations: () => request<Configuration[]>('/api/v2/configurations'),
  // Cambia la visibilidad de una configuración inactiva en el panel.
  setConfigurationHidden: (id: string, hidden: boolean) => request<Configuration>(`/api/v2/configurations/${id}/visibility`, { method: 'PATCH', body: JSON.stringify({ hidden }) }),
  // Elimina la configuración inactiva seleccionada.
  deleteConfiguration: (id: string) => request<{ ok: boolean }>(`/api/v2/configurations/${id}`, { method: 'DELETE' }),
  // Elimina una configuración inactiva y su historial de recuperación.
  purgeConfiguration: (id: string, confirmation: string) => request<{ ok: boolean; deployments: number; snapshots: number }>(`/api/v2/configurations/${id}/purge`, { method: 'POST', body: JSON.stringify({ confirmation }) }),
  // Prepara el plan de cambios para la configuración seleccionada.
  plan: (id: string) => request<PlanReview>(`/api/v2/configurations/${id}/plan`, { method: 'POST' }),
  // Inicia el despliegue de la configuración elegida.
  deploy: (id: string, apply: boolean, confirmation?: string, managementConfirmation?: string) => request<Deployment>(`/api/v2/configurations/${id}/deploy`, { method: 'POST', body: JSON.stringify({ apply, confirmation, managementConfirmation }), signal: AbortSignal.timeout(120000) }),
  // Confirma el acceso de administración y cierra el plazo de reversión automática.
  confirmDeployment: (id: string) => request<Deployment>(`/api/v2/deployments/${id}/confirm`, { method: 'POST', signal: AbortSignal.timeout(30000) }),
  // Enumera los despliegues registrados y sus estados.
  deployments: () => request<Deployment[]>('/api/v2/deployments'),
  // Revierte el despliegue al estado guardado antes de aplicarlo.
  rollback: (id: string) => request<Deployment>(`/api/v2/deployments/${id}/rollback`, { method: 'POST' }),
  // Enumera los puntos de recuperación y comprueba su integridad.
  snapshots: () => request<RecoverySnapshot[]>('/api/v2/recovery/snapshots'),
  // Enumera los respaldos del host con su tamaño, fecha e integridad.
  backups: () => request<HostBackup[]>('/api/v2/recovery/backups'),
  // Comprueba la integridad del snapshot y recupera su estado de red.
  restoreSnapshot: (id: string, confirmation: string) => request<Deployment>(`/api/v2/recovery/snapshots/${id}/restore`, { method: 'POST', body: JSON.stringify({ confirmation }) }),
  // Elimina el snapshot y desvincula los despliegues que lo referenciaban.
  deleteSnapshot: (id: string, confirmation: string) => request<{ ok: boolean; detached_deployments: number }>(`/api/v2/recovery/snapshots/${id}`, { method: 'DELETE', body: JSON.stringify({ confirmation }) }),
  // Inicia la recuperación del host a partir del respaldo seleccionado.
  restoreBackup: (name: string, confirmation: string) => request<{ ok: boolean; unit: string; backup: string }>(`/api/v2/recovery/backups/${encodeURIComponent(name)}/restore`, { method: 'POST', body: JSON.stringify({ confirmation }) }),
  // Selecciona el snapshot íntegro más reciente para restaurarlo.
  restoreLastKnownGood: (confirmation: string) => request<Deployment>('/api/v2/recovery/last-known-good', { method: 'POST', body: JSON.stringify({ confirmation }) }),
  // Consulta los eventos del registro de auditoría.
  auditEvents: () => request<AuditEvent[]>('/api/v2/audit/events'),
  // Consulta los perfiles de escenario guardados.
  scenarios: () => request<ScenarioProfile[]>('/api/v2/scenarios'),
  // Guarda un perfil nuevo o reemplaza el perfil editado.
  saveScenario: (profile: ScenarioDraft, id?: string) => request<ScenarioProfile>(id ? `/api/v2/scenarios/${id}` : '/api/v2/scenarios', { method: id ? 'PUT' : 'POST', body: JSON.stringify(profile) }),
  // Actualiza el historial y el progreso de la ejecución activa.
  scenarioRuns: () => request<ScenarioRun[]>('/api/v2/scenario-runs'),
  // Ejecuta una copia del perfil guardado.
  startScenario: (id: string) => request<ScenarioRun>(`/api/v2/scenario-runs/${id}`, { method: 'POST' }),
  // Cancela la ejecución o reintenta recuperar su cola.
  cancelScenario: (id: string) => request<ScenarioRun>(`/api/v2/scenario-runs/${id}/cancel`, { method: 'POST' }),
  // Consulta qué sentidos y parámetros admite la interfaz antes de iniciar.
  scenarioCapabilities: (device: string) => request<ScenarioCapabilities>(`/api/v2/scenario-capabilities/${encodeURIComponent(device)}`),
  // Consulta las métricas y los criterios de una ejecución.
  scenarioReport: (id: string) => request<ScenarioReport>(`/api/v2/scenario-runs/${id}/report`),
  // Descarga el informe con el nombre asignado por la API.
  downloadScenarioReport: (id: string, format: 'json' | 'csv') => download(`/api/v2/scenario-runs/${id}/report.${format}`),
  // Consulta la versión instalada y las publicaciones disponibles.
  releases: () => request<ReleaseStatus>('/api/v2/system/releases'),
  // Consulta si hay una credencial de GitHub configurada para las actualizaciones.
  githubTokenStatus: () => request<GitHubTokenStatus>('/api/v2/system/github-token'),
  // Guarda el token de GitHub para futuras consultas de versiones.
  setGitHubToken: (token: string) => request<GitHubTokenStatus>('/api/v2/system/github-token', { method: 'PUT', body: JSON.stringify({ token }) }),
  // Elimina el token guardado para las actualizaciones desde GitHub.
  clearGitHubToken: () => request<GitHubTokenStatus>('/api/v2/system/github-token', { method: 'DELETE' }),
  // Programa la instalación de la versión solicitada.
  updateSystem: (version: string, confirmation: string) => request<{ ok: boolean; unit: string; version: string; mode?: string }>('/api/v2/system/update', { method: 'POST', body: JSON.stringify({ version, confirmation }) }),
  // Consulta la configuración y el estado de HTTPS.
  tlsStatus: () => request<TlsStatus>('/api/v2/system/tls'),
  // Valida e instala el material TLS que usará el servicio HTTPS.
  installTls: (payload: { mode: string; certificateData: string; keyData?: string; password?: string; confirmation: string }) => request<{ ok: boolean; restart_scheduled: boolean; certificate?: TlsStatus }>('/api/v2/system/tls', { method: 'POST', body: JSON.stringify(payload), signal: AbortSignal.timeout(120000) }),
  // Recupera las preferencias visuales del panel.
  appearance: () => request<AppearanceSettings>('/api/v2/preferences/appearance'),
  // Guarda los cambios de apariencia del panel.
  updateAppearance: (payload: AppearanceSettings) => request<AppearanceSettings>('/api/v2/preferences/appearance', { method: 'PUT', body: JSON.stringify(payload) }),
  // Aplica los parámetros de latencia, variación y pérdida a la interfaz seleccionada.
  netem: (payload: { interface: string; delayMs: number; jitterMs: number; lossPercent: number }) => request('/api/v2/operations/netem', { method: 'POST', body: JSON.stringify(payload) }),
  // Enumera las capturas de tráfico disponibles.
  captures: () => request<PacketCapture[]>('/api/v2/operations/captures'),
  // Inicia una captura de tráfico con los límites y filtros solicitados.
  startCapture: (payload: { interface: string; filterMode: string; host?: string; network?: string; port?: number; protocol?: string; durationSeconds: number; maxSizeMb: number }) => request<PacketCapture>('/api/v2/operations/captures', { method: 'POST', body: JSON.stringify(payload) }),
  // Detiene la captura identificada y conserva su archivo.
  stopCapture: (id: string) => request(`/api/v2/operations/captures/${id}/stop`, { method: 'POST' }),
  // Elimina la captura seleccionada y sus datos asociados.
  deleteCapture: (id: string) => request(`/api/v2/operations/captures/${id}`, { method: 'DELETE' }),
  // Recupera el archivo de captura para descargarlo.
  downloadCapture: (id: string) => download(`/api/v2/operations/captures/${id}/download`),
  // Solicita el reinicio del servicio seleccionado.
  restart: (service: string) => request('/api/v2/operations/services/restart', { method: 'POST', body: JSON.stringify({ service }) }),
  // Enumera los bots configurados con sus permisos y estado.
  bots: () => request<TelegramBot[]>('/api/v2/telegram/bots'),
  // Consulta la identidad del bot y los chats detectables mediante Telegram.
  discoverBot: (token: string) => request<TelegramDiscovery>('/api/v2/telegram/discover', { method: 'POST', body: JSON.stringify({ token }) }),
  // Registra el bot con sus credenciales, permisos y chats autorizados.
  createBot: (payload: { token: string; permission: TelegramPermission }) => request<TelegramBotCreated>('/api/v2/telegram/bots', { method: 'POST', body: JSON.stringify(payload) }),
  // Actualiza los permisos, chats autorizados o estado del bot.
  updateBot: (id: string, payload: { enabled?: boolean; permission?: TelegramPermission; allowed_chat_ids?: number[] }) => request<TelegramBot>(`/api/v2/telegram/bots/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  // Solicita un mensaje de prueba al chat configurado.
  testBot: (id: string, chatId: number) => request(`/api/v2/telegram/bots/${id}/test`, { method: 'POST', body: JSON.stringify({ chat_id: chatId }) }),
  // Sincroniza la configuración del webhook del bot con Telegram.
  syncBot: (id: string, publicBaseUrl: string) => request<{ ok: boolean; webhook_url: string }>(`/api/v2/telegram/bots/${id}/sync`, { method: 'POST', body: JSON.stringify({ publicBaseUrl }) }),
  // Prepara el bot para recibir actualizaciones por sondeo.
  enableBotPolling: (id: string) => request<{ ok: boolean; transport: string }>(`/api/v2/telegram/bots/${id}/polling`, { method: 'POST' }),
}
