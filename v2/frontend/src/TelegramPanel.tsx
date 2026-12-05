import { Bot, RefreshCw, Save, Search, ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import { api } from './api'
import type { TelegramBot, TelegramDiscovery, TelegramPermission } from './types'

type Props = { bots: TelegramBot[]; isAdmin: boolean; canOperate: boolean; onNotice: (message: string) => void; onRefresh: () => Promise<void> }

// Presenta los bots registrados y las opciones de conexión a Telegram.
export function TelegramPanel({ bots, isAdmin, canOperate, onNotice, onRefresh }: Props) {
  const [token, setToken] = useState(''); const [permission, setPermission] = useState<TelegramPermission>('operate')
  const [baseUrl, setBaseUrl] = useState(''); const [discovery, setDiscovery] = useState<TelegramDiscovery | null>(null); const [busy, setBusy] = useState(false)
  // Consulta Telegram para identificar el bot y los chats disponibles.
  const detect = async () => {
    if (!token) return
    setBusy(true)
    try { const result = await api.discoverBot(token); setDiscovery(result); onNotice(result.chat_ids.length ? `${result.chat_ids.length} conversación(es) detectadas.` : 'Bot válido, pero aún no hay chats. Envía /start en Telegram y detecta nuevamente.') }
    catch (error) { onNotice(error instanceof Error ? error.message : 'No se pudo validar el bot.') }
    finally { setBusy(false) }
  }
  // Envía las credenciales, permisos y chats para registrar el bot.
  const create = async () => {
    setBusy(true)
    try {
      const created = await api.createBot({ token, permission }); setToken(''); setDiscovery(null)
      let message = `Bot ${created.bot.name} creado con Chat ID autodetectado y polling automático activo.`
      if (baseUrl) { try { await api.syncBot(created.bot.id, baseUrl); message = 'Bot creado y webhook HTTPS sincronizado.' } catch (error) { message += ` Webhook opcional no configurado: ${error instanceof Error ? error.message : 'error'}` } }
      onNotice(message); await onRefresh()
    } catch (error) { onNotice(error instanceof Error ? error.message : 'No se pudo crear el bot.') }
    finally { setBusy(false) }
  }
  // Registra la URL pública de recepción para el bot seleccionado.
  const sync = async (bot: TelegramBot) => { if (!baseUrl) { onNotice('Indica la URL pública HTTPS.'); return } try { await api.syncBot(bot.id, baseUrl); onNotice('Webhook sincronizado.'); await onRefresh() } catch (error) { onNotice(error instanceof Error ? error.message : 'No se pudo sincronizar.') } }
  // Cambia el bot a la recepción por sondeo.
  const usePolling = async (bot: TelegramBot) => { try { await api.enableBotPolling(bot.id); onNotice('Polling automático activado. Los botones ya no dependen de una URL pública.'); await onRefresh() } catch (error) { onNotice(error instanceof Error ? error.message : 'No se pudo activar polling.') } }
  // Solicita el envío de un mensaje de prueba al chat permitido.
  const test = async (bot: TelegramBot) => { try { await api.testBot(bot.id, bot.allowed_chat_ids[0]); onNotice('Menú profesional enviado al chat detectado.') } catch (error) { onNotice(error instanceof Error ? error.message : 'No se pudo probar el bot.') } }
  return <section className="workspace configure-grid">{isAdmin && <section className="panel form-panel"><div className="panel-heading"><div><span className="eyebrow">Autodetección segura</span><h1>Bot de Telegram</h1></div><Bot size={23} /></div><p className="security-note">Crea el bot con BotFather, envíale <code>/start</code> y proporciona únicamente el token. WAN_SIM detectará el Chat ID y recibirá los botones automáticamente.</p><label>Token del bot<input type="password" autoComplete="new-password" value={token} placeholder="123456:ABC..." onChange={event => { setToken(event.target.value); setDiscovery(null) }} /></label><label>Permiso<select value={permission} onChange={event => setPermission(event.target.value as TelegramPermission)}><option value="read">Sólo lectura</option><option value="operate">Operación / Netem</option><option value="admin">Administración</option></select></label><label>URL pública HTTPS, opcional y avanzada<input value={baseUrl} placeholder="https://wansim.example.com" onChange={event => setBaseUrl(event.target.value)} /><small>Déjala vacía para usar polling automático en Ubuntu.</small></label><div className="button-row"><button className="secondary-button" disabled={busy || !token} onClick={() => void detect()}><Search size={16} />Detectar</button><button className="primary-button" disabled={busy || !token || !discovery?.chat_ids.length} onClick={() => void create()}><Save size={16} />Crear bot</button></div>{discovery && <div className="discovery-result"><strong>@{discovery.username || discovery.name}</strong>{discovery.chats.map(chat => <span key={chat.id}>{chat.title} · {chat.id} · {chat.type}</span>)}</div>}</section>}<section className="panel full"><div className="panel-heading"><div><span className="eyebrow">Menú: estado, interfaces y degradación</span><h2>Bots conectados</h2></div><ShieldCheck size={22} /></div><div className="table-wrap"><table><thead><tr><th>Nombre</th><th>Token</th><th>Chats detectados</th><th>Rol</th><th>Recepción</th><th>Estado</th><th></th></tr></thead><tbody>{bots.length ? bots.map(bot => <tr key={bot.id}><td><strong>{bot.name}</strong></td><td>{bot.token_hint}</td><td>{bot.allowed_chat_ids.join(', ')}</td><td>{bot.permission}</td><td>{bot.webhook_url ? 'Webhook HTTPS' : 'Polling automático'}</td><td><span className={bot.enabled ? 'good' : 'muted'}>{bot.enabled ? 'habilitado' : 'deshabilitado'}</span></td><td><div className="button-row inline">{isAdmin && bot.webhook_url && <button className="secondary-button compact" onClick={() => void usePolling(bot)}>Usar polling</button>}{isAdmin && <button className="secondary-button compact" onClick={() => void sync(bot)}><RefreshCw size={14} />Webhook</button>}{canOperate && <button className="secondary-button compact" onClick={() => void test(bot)}>Probar menú</button>}{isAdmin && <button className="secondary-button compact" onClick={() => void api.updateBot(bot.id, { enabled: !bot.enabled }).then(onRefresh).catch(error => onNotice(error.message))}>{bot.enabled ? 'Deshabilitar' : 'Habilitar'}</button>}</div></td></tr>) : <tr><td colSpan={7} className="empty">Sin bots configurados</td></tr>}</tbody></table></div></section></section>
}
