import { useEffect, useState } from 'react'
import { FileKey2, LockKeyhole, RefreshCw, Upload } from 'lucide-react'
import { api } from './api'
import type { TlsStatus } from './types'

type Props = { onNotice: (message: string) => void }
type Mode = 'pem' | 'pem-bundle' | 'pfx' | 'der'

// Lee un archivo del formulario y lo codifica en base64 para la API.
async function fileBase64(file: File | null) {
  if (!file) return ''
  if (file.size > 3_000_000) throw new Error(`${file.name} excede el límite de 3 MB.`)
  const bytes = new Uint8Array(await file.arrayBuffer())
  let binary = ''
  for (let offset = 0; offset < bytes.length; offset += 0x8000) binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000))
  return btoa(binary)
}

// Muestra el estado HTTPS y el formulario de instalación de certificados.
export function TlsPanel({ onNotice }: Props) {
  const [status, setStatus] = useState<TlsStatus | null>(null)
  const [mode, setMode] = useState<Mode>('pem')
  const [certificate, setCertificate] = useState<File | null>(null)
  const [key, setKey] = useState<File | null>(null)
  const [password, setPassword] = useState('')
  const [confirmation, setConfirmation] = useState('')
  const [busy, setBusy] = useState(false)
  // Consulta el estado TLS después de cargar o modificar el certificado.
  const refresh = async () => {
    try { setStatus(await api.tlsStatus()) }
    catch (error) { onNotice(error instanceof Error ? error.message : 'No se pudo consultar TLS.') }
  }
  useEffect(() => { void refresh() }, [])
  // Envía el material de certificado y la confirmación de instalación.
  const install = async () => {
    if (!certificate) return
    setBusy(true)
    try {
      const result = await api.installTls({
        mode, certificateData: await fileBase64(certificate), keyData: await fileBase64(key), password, confirmation,
      })
      setStatus(result.certificate ?? status)
      setConfirmation(''); setPassword('')
      onNotice(result.restart_scheduled ? 'Certificado validado e instalado. El panel HTTPS se está recargando.' : 'Certificado validado en modo de simulación.')
    } catch (error) { onNotice(error instanceof Error ? error.message : 'No se pudo instalar el certificado.') }
    finally { setBusy(false) }
  }
  const requiresKey = mode === 'pem' || mode === 'der'
  return <section className="workspace tls-grid">
    <section className="panel"><div className="panel-heading"><div><span className="eyebrow">Publicación segura</span><h1>Certificado HTTPS</h1></div><LockKeyhole size={23} /></div>
      <div className={`certificate-status ${status?.valid ? 'active' : ''}`}><strong>{status?.installed ? status.valid === false ? 'Certificado con error' : 'Certificado instalado' : 'Sin certificado instalado'}</strong><span>Modo: {status?.mode ?? '-'}</span>{status?.subject && <span>{status.subject}</span>}{status?.issuer && <span>{status.issuer}</span>}{status?.expires_at && <span>Vence: {status.expires_at}</span>}</div>
      <button className="secondary-button" onClick={() => void refresh()}><RefreshCw size={16} />Actualizar estado</button>
    </section>
    <section className="panel"><div className="panel-heading"><div><span className="eyebrow">Carga y normalización</span><h2>Instalar certificado</h2></div><FileKey2 size={22} /></div>
      <label>Formato<select value={mode} onChange={event => { setMode(event.target.value as Mode); setCertificate(null); setKey(null); setPassword(''); setConfirmation('') }}><option value="pem">PEM: certificado y clave separados</option><option value="pem-bundle">PEM bundle: certificado y clave juntos</option><option value="pfx">PFX / PKCS12</option><option value="der">DER: certificado y clave separados</option></select></label>
      <label>{mode === 'pfx' ? 'Archivo PFX / P12 / PKCS12' : mode === 'pem-bundle' ? 'Bundle PEM' : 'Certificado'}<input type="file" accept={mode === 'pfx' ? '.pfx,.p12,.pkcs12' : mode === 'der' ? '.der,.cer,.crt' : '.pem,.crt,.cer'} onChange={event => setCertificate(event.target.files?.[0] ?? null)} /></label>
      {requiresKey && <label>Clave privada<input type="file" accept={mode === 'der' ? '.der,.key' : '.pem,.key'} onChange={event => setKey(event.target.files?.[0] ?? null)} /></label>}
      <label>Contraseña de la clave o contenedor, si aplica<input type="password" autoComplete="new-password" value={password} onChange={event => setPassword(event.target.value)} /></label>
      <p className="security-note">Los archivos se validan en el agente, se normalizan a PEM y reemplazan el certificado únicamente si la clave corresponde. El certificado anterior se respalda.</p>
      <code className="confirmation-code">INSTALAR CERTIFICADO</code><label>Confirmación<input value={confirmation} onChange={event => setConfirmation(event.target.value)} /></label>
      <button className="primary-button" disabled={busy || !certificate || (requiresKey && !key) || confirmation !== 'INSTALAR CERTIFICADO'} onClick={() => void install()}><Upload size={16} />Validar e instalar</button>
    </section>
  </section>
}
