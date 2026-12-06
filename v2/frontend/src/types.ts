export type Topology = 'nat' | 'bridge'
export type LanMode = 'vlan' | 'access'

export type L3Link = {
  wan: string; lan: string; lanMode: LanMode; vlans: number; startVlan: number; baseOctet: number
  wanMode: 'dhcp' | 'manual'; wanCidr?: string; wanGateway?: string
}
export type Config = {
  topology: Topology; dhcpEnabled: boolean
  l3: { segment: '10.254' | '172.16' | '192.168'; links: L3Link[] }
  bridge: { pairs: { input: string; output: string }[] }
}
export type ConfigPayload = Omit<Config, 'l3' | 'bridge'> & { l3?: Config['l3']; bridge?: Config['bridge'] }
export type Configuration = { id: string; name: string; state: string; hidden?: boolean; config: Config; created_at: string; updated_at: string }
export type Action = { id: string; phase: string; description: string; command: string[]; undo?: string[] }
export type Deployment = { id: string; configuration_id: string; status: string; plan: Action[]; result: Record<string, unknown>; created_at: string; updated_at: string }
export type NetemStatus = { active: boolean; delay_ms: number; jitter_ms: number; loss_percent: number; raw?: string }
export type NetworkInterface = {
  name: string; mac: string; state: string; ips: string[]; rx_bytes: number; tx_bytes: number; is_management?: boolean
  rx_mbps?: number; tx_mbps?: number; total_mbps?: number; netem?: NetemStatus
}
export type Service = { name: string; active: string; enabled: string }
export type Lease = { ip: string; mac: string; host: string; state: string }
export type Overview = { execution_mode: string; interfaces: NetworkInterface[]; services: Service[]; leases: Lease[]; active_configuration: Configuration | null; deployments: Deployment[] }
export type TelegramPermission = 'read' | 'operate' | 'admin'
export type TelegramBot = { id: string; name: string; token_hint: string; allowed_chat_ids: number[]; permission: TelegramPermission; enabled: boolean; webhook_url?: string; created_at: string; updated_at: string }
export type TelegramBotCreated = { bot: TelegramBot; webhook_secret: string }
export type PreflightIssue = { severity: 'error' | 'warning' | 'recommendation'; code: string; title: string; detail: string; interfaces: string[] }
export type PreflightReport = {
  ok: boolean; can_apply: boolean; mode: string; missing_interfaces: string[]; selected_interfaces: string[]
  management_interfaces: string[]; protected_interfaces: string[]; requires_management_confirmation: boolean
  issues: PreflightIssue[]
}
export type ConfigurationComparison = {
  current_name: string; proposed_name: string; current: string[]; proposed: string[]; changes: string[]
}
export type PlanReview = {
  configuration_id: string; execution_mode: string; actions: Action[]; preflight: PreflightReport
  comparison: ConfigurationComparison; management_confirmation_phrase: string
}
export type UserRole = 'viewer' | 'operator' | 'admin'
export type Identity = { id: string; username: string; role: UserRole; auth: 'session' | 'api_key'; expires_at?: string }
export type User = { id: string; username: string; role: UserRole; enabled: boolean; created_at: string; updated_at: string }
export type RecoverySnapshot = {
  id: string; configuration_id: string; created_at: string; version: string; checksum: string
  integrity: boolean; topology: string
}
export type HostBackup = {
  name: string; size: number; created_at: string; checksum: string; integrity: boolean
}
export type DoctorCheck = {
  component: string; status: 'ok' | 'warning' | 'error'; title: string; detail: string
  remediation: string; restart_service: string
}
export type DoctorReport = {
  generated_at: string; status: 'ok' | 'warning' | 'error'
  summary: { ok: number; warning: number; error: number }; checks: DoctorCheck[]
}
export type AuditEvent = {
  id: string; actor: string; role: string; action: string; target: string
  detail: Record<string, unknown>; created_at: string
}
export type ReleaseStatus = {
  ok: boolean; current: string; latest?: string; latest_stable?: string; update_available?: boolean
  releases: string[]; error?: string
}
export type GitHubTokenStatus = { configured: boolean; can_set: boolean }
export type AppearanceSettings = {
  primary: string; secondary: string; header: string; background: string; surface: string; text: string
  icon: 'router' | 'network' | 'gauge' | 'workflow'; font: 'system' | 'humanist' | 'technical' | 'mono'
  panel_name: string; login_message: string; brand_image: string
}
export type PacketCapture = {
  id: string; interface: string; filter_mode: 'raw' | 'host' | 'network' | 'port' | 'protocol'; filter: string
  duration_seconds: number; max_size_mb: number; created_at: string; expires_at: string
  status: 'running' | 'completed' | 'simulated'; size: number; file_name: string
}
export type TelegramDiscovery = { name: string; username: string; chat_ids: number[]; chats: Array<{ id: number; title: string; type: string }> }
export type TlsStatus = {
  installed: boolean; valid?: boolean; mode: string; subject?: string; issuer?: string
  expires_at?: string; serial?: string; error?: string
}

export type ScenarioImpairment = {
  delay_ms: number
  jitter_ms: number
  loss_percent: number
  burst_length?: number | null
  rate_kbit?: number | null
}

// Los parámetros de primer nivel degradan la salida; `ingress`, la entrada mediante IFB.
export type ScenarioPhase = ScenarioImpairment & {
  name: string
  duration_seconds: number
  ingress?: ScenarioImpairment | null
}

export type ScenarioCapability = { supported: boolean | null; reason: string | null }
export type ScenarioCapabilities = {
  interface: string
  mode: 'dry-run' | 'host'
  egress: ScenarioCapability
  ingress: ScenarioCapability
  rate: boolean
  burst_loss: boolean
}

export type ScenarioDraft = { name: string; interface: string; phases: ScenarioPhase[] }
export type ScenarioProfile = ScenarioDraft & { id: string }
export type ScenarioRun = {
  id: string
  profile_id: string | null
  profile: ScenarioDraft
  actor: string
  mode: 'dry-run' | 'host'
  status: 'RUNNING' | 'COMPLETED' | 'CANCELLED' | 'FAILED' | 'INTERRUPTED' | 'RECOVERY_PENDING'
  created_at: string
  finished_at: string | null
  phase_index: number | null
  phases: Array<{ index: number; started_at: string }>
  error: string | null
  recovery_error?: string
}


export type ScenarioMetrics = {
  samples: number
  rtt_p95_ms: number | null
  loss_percent: number | null
  http_availability_percent: number | null
}
export type ScenarioReport = {
  run_id: string
  result: string
  metrics: ScenarioMetrics
  phases: Array<ScenarioMetrics & { index: number; name: string }>
  recovery_seconds: number | null
  recovery_status: string
  unattributed_samples: number
  criteria: Array<{ criterion: string; limit: number; value: number | null; passed: boolean | null }>
}
