import type {
  AppearanceSettings, AuditEvent, ConfigPayload, Configuration, Deployment, DoctorReport, GitHubTokenStatus, Identity, Overview, PacketCapture, PlanReview, ReleaseStatus, TlsStatus,
  HostBackup, RecoverySnapshot, TelegramBot, TelegramBotCreated, TelegramDiscovery, TelegramPermission, User, UserRole,
} from './types'

let operatorKey = ''
let sessionToken = ''

export function configureApiKey(value: string) {
  operatorKey = value
  if (value) sessionToken = ''
}

export function configureSessionToken(value: string) {
  sessionToken = value
  if (value) operatorKey = ''
}

function authHeaders(): Record<string, string> {
  if (operatorKey) return { 'X-WAN-SIM-API-Key': operatorKey }
  if (sessionToken) return { Authorization: `Bearer ${sessionToken}` }
  return { 'X-WAN-SIM-Session': 'cookie' }
}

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
  health: () => request<{ ok: boolean; version: string; execution_mode: string; users_configured: boolean }>('/health'),
  login: (username: string, password: string, remember = false) => request<{ token: string; expires_at: string; remember: boolean; user: User }>('/api/v2/auth/login', { method: 'POST', body: JSON.stringify({ username, password, remember }) }),
  logout: () => request<{ ok: boolean }>('/api/v2/auth/logout', { method: 'POST' }),
  me: () => request<Identity>('/api/v2/auth/me'),
  users: () => request<User[]>('/api/v2/auth/users'),
  createUser: (payload: { username: string; password: string; role: UserRole }) => request<User>('/api/v2/auth/users', { method: 'POST', body: JSON.stringify(payload) }),
  updateUser: (id: string, payload: { role?: UserRole; enabled?: boolean; password?: string }) => request<User>(`/api/v2/auth/users/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  deleteUser: (id: string) => request<{ ok: boolean }>(`/api/v2/auth/users/${id}`, { method: 'DELETE' }),
  changePassword: (currentPassword: string, newPassword: string) => request<{ ok: boolean; reauthenticate: boolean }>('/api/v2/auth/password', { method: 'POST', body: JSON.stringify({ currentPassword, newPassword }) }),
  overview: () => request<Overview>('/api/v2/operations/overview'),
  interfaceAction: (interfaceName: string, action: 'up' | 'down' | 'restart') => request(`/api/v2/operations/interfaces/action`, { method: 'POST', body: JSON.stringify({ interface: interfaceName, action }) }),
  doctor: () => request<DoctorReport>('/api/v2/operations/doctor'),
  createConfig: (name: string, config: ConfigPayload) => request<Configuration>('/api/v2/configurations', { method: 'POST', body: JSON.stringify({ name, config }) }),
  configurations: () => request<Configuration[]>('/api/v2/configurations'),
  setConfigurationHidden: (id: string, hidden: boolean) => request<Configuration>(`/api/v2/configurations/${id}/visibility`, { method: 'PATCH', body: JSON.stringify({ hidden }) }),
  deleteConfiguration: (id: string) => request<{ ok: boolean }>(`/api/v2/configurations/${id}`, { method: 'DELETE' }),
  purgeConfiguration: (id: string, confirmation: string) => request<{ ok: boolean; deployments: number; snapshots: number }>(`/api/v2/configurations/${id}/purge`, { method: 'POST', body: JSON.stringify({ confirmation }) }),
  plan: (id: string) => request<PlanReview>(`/api/v2/configurations/${id}/plan`, { method: 'POST' }),
  deploy: (id: string, apply: boolean, confirmation?: string, managementConfirmation?: string) => request<Deployment>(`/api/v2/configurations/${id}/deploy`, { method: 'POST', body: JSON.stringify({ apply, confirmation, managementConfirmation }), signal: AbortSignal.timeout(120000) }),
  confirmDeployment: (id: string) => request<Deployment>(`/api/v2/deployments/${id}/confirm`, { method: 'POST', signal: AbortSignal.timeout(30000) }),
  deployments: () => request<Deployment[]>('/api/v2/deployments'),
  rollback: (id: string) => request<Deployment>(`/api/v2/deployments/${id}/rollback`, { method: 'POST' }),
  snapshots: () => request<RecoverySnapshot[]>('/api/v2/recovery/snapshots'),
  backups: () => request<HostBackup[]>('/api/v2/recovery/backups'),
  restoreSnapshot: (id: string, confirmation: string) => request<Deployment>(`/api/v2/recovery/snapshots/${id}/restore`, { method: 'POST', body: JSON.stringify({ confirmation }) }),
  deleteSnapshot: (id: string, confirmation: string) => request<{ ok: boolean; detached_deployments: number }>(`/api/v2/recovery/snapshots/${id}`, { method: 'DELETE', body: JSON.stringify({ confirmation }) }),
  restoreBackup: (name: string, confirmation: string) => request<{ ok: boolean; unit: string; backup: string }>(`/api/v2/recovery/backups/${encodeURIComponent(name)}/restore`, { method: 'POST', body: JSON.stringify({ confirmation }) }),
  restoreLastKnownGood: (confirmation: string) => request<Deployment>('/api/v2/recovery/last-known-good', { method: 'POST', body: JSON.stringify({ confirmation }) }),
  auditEvents: () => request<AuditEvent[]>('/api/v2/audit/events'),
  releases: () => request<ReleaseStatus>('/api/v2/system/releases'),
  githubTokenStatus: () => request<GitHubTokenStatus>('/api/v2/system/github-token'),
  setGitHubToken: (token: string) => request<GitHubTokenStatus>('/api/v2/system/github-token', { method: 'PUT', body: JSON.stringify({ token }) }),
  clearGitHubToken: () => request<GitHubTokenStatus>('/api/v2/system/github-token', { method: 'DELETE' }),
  updateSystem: (version: string, confirmation: string) => request<{ ok: boolean; unit: string; version: string; mode?: string }>('/api/v2/system/update', { method: 'POST', body: JSON.stringify({ version, confirmation }) }),
  tlsStatus: () => request<TlsStatus>('/api/v2/system/tls'),
  installTls: (payload: { mode: string; certificateData: string; keyData?: string; password?: string; confirmation: string }) => request<{ ok: boolean; restart_scheduled: boolean; certificate?: TlsStatus }>('/api/v2/system/tls', { method: 'POST', body: JSON.stringify(payload), signal: AbortSignal.timeout(120000) }),
  appearance: () => request<AppearanceSettings>('/api/v2/preferences/appearance'),
  updateAppearance: (payload: AppearanceSettings) => request<AppearanceSettings>('/api/v2/preferences/appearance', { method: 'PUT', body: JSON.stringify(payload) }),
  netem: (payload: { interface: string; delayMs: number; jitterMs: number; lossPercent: number }) => request('/api/v2/operations/netem', { method: 'POST', body: JSON.stringify(payload) }),
  captures: () => request<PacketCapture[]>('/api/v2/operations/captures'),
  startCapture: (payload: { interface: string; filterMode: string; host?: string; network?: string; port?: number; protocol?: string; durationSeconds: number; maxSizeMb: number }) => request<PacketCapture>('/api/v2/operations/captures', { method: 'POST', body: JSON.stringify(payload) }),
  stopCapture: (id: string) => request(`/api/v2/operations/captures/${id}/stop`, { method: 'POST' }),
  deleteCapture: (id: string) => request(`/api/v2/operations/captures/${id}`, { method: 'DELETE' }),
  downloadCapture: (id: string) => download(`/api/v2/operations/captures/${id}/download`),
  restart: (service: string) => request('/api/v2/operations/services/restart', { method: 'POST', body: JSON.stringify({ service }) }),
  bots: () => request<TelegramBot[]>('/api/v2/telegram/bots'),
  discoverBot: (token: string) => request<TelegramDiscovery>('/api/v2/telegram/discover', { method: 'POST', body: JSON.stringify({ token }) }),
  createBot: (payload: { token: string; permission: TelegramPermission }) => request<TelegramBotCreated>('/api/v2/telegram/bots', { method: 'POST', body: JSON.stringify(payload) }),
  updateBot: (id: string, payload: { enabled?: boolean; permission?: TelegramPermission; allowed_chat_ids?: number[] }) => request<TelegramBot>(`/api/v2/telegram/bots/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
  testBot: (id: string, chatId: number) => request(`/api/v2/telegram/bots/${id}/test`, { method: 'POST', body: JSON.stringify({ chat_id: chatId }) }),
  syncBot: (id: string, publicBaseUrl: string) => request<{ ok: boolean; webhook_url: string }>(`/api/v2/telegram/bots/${id}/sync`, { method: 'POST', body: JSON.stringify({ publicBaseUrl }) }),
  enableBotPolling: (id: string) => request<{ ok: boolean; transport: string }>(`/api/v2/telegram/bots/${id}/polling`, { method: 'POST' }),
}
