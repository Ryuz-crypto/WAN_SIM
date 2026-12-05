import { ArrowRight, Cable, Globe2, Network, Router } from 'lucide-react'
import type { Config, L3Link } from './types'

export type TopologyView = 'technical' | 'human'

type Props = { config: Config; view: TopologyView }

// Calcula las etiquetas LAN o VLAN que corresponden al enlace.
function vlanLabels(link: L3Link) {
  if (link.lanMode === 'access') return ['Acceso sin etiqueta']
  return Array.from({ length: Math.min(link.vlans, 8) }, (_, index) => `VLAN ${link.startVlan + index}`)
}

// Dibuja un nodo del diagrama con el icono y los datos de su función.
function Node({ kind, title, detail }: { kind: 'edge' | 'interface' | 'engine' | 'isp'; title: string; detail: string }) {
  const Icon = kind === 'edge' ? Router : kind === 'interface' ? Cable : kind === 'engine' ? Network : Globe2
  return <div className={`topology-node ${kind}`}><Icon size={20} /><strong>{title}</strong><span>{detail}</span></div>
}

// Representa la conexión visual entre dos nodos del diagrama.
function Connector() {
  return <div className="topology-connector" aria-hidden="true"><ArrowRight size={18} /></div>
}

// Representa la topología mediante sus interfaces y componentes de red.
function TechnicalDiagram({ config }: { config: Config }) {
  if (config.topology === 'bridge') return <div className="diagram technical-diagram" aria-label="Topología técnica Bridge">{(config.bridge?.pairs ?? []).map((pair, index) => <div className="flow" key={index}><span>{pair.input || 'Entrada'}</span><i /><b>Bridge {index + 1}</b><i /><span>{pair.output || 'Salida'}</span></div>)}</div>
  return <div className="diagram technical-diagram" aria-label="Topología técnica L3">{(config.l3?.links ?? []).map((link, index) => <div className="flow" key={index}><span>{link.lan || 'LAN'}</span><i /><b>{link.lanMode === 'access' ? 'Acceso' : `VLAN ${link.startVlan}-${link.startVlan + link.vlans - 1}`}</b><i /><span>{link.wan || 'WAN'}</span></div>)}</div>
}

// Dibuja una vista simplificada de los pares conectados por puentes.
function HumanBridge({ config }: { config: Config }) {
  return <div className="human-topology bridge-topology" aria-label="Topología humana Bridge">{(config.bridge?.pairs ?? []).map((pair, index) => <div className="human-topology-row" key={index}>
    <Node kind="edge" title={`EdgeConnect ${index * 2 + 1}`} detail="Equipo de entrada" /><Connector />
    <Node kind="interface" title={pair.input || 'Interfaz de entrada'} detail="Entrada WAN" /><Connector />
    <Node kind="engine" title="Engine / Bridge" detail={`Bridge ${index + 1} · L2 transparente`} /><Connector />
    <Node kind="interface" title={pair.output || 'Interfaz de salida'} detail="Salida WAN" /><Connector />
    <Node kind="edge" title={`EdgeConnect ${index * 2 + 2}`} detail="Equipo de salida" />
  </div>)}</div>
}

// Dibuja una vista simplificada de los enlaces entre WAN y LAN.
function HumanL3({ config }: { config: Config }) {
  return <div className="human-topology l3-topology" aria-label="Topología humana L3">{(config.l3?.links ?? []).map((link, index) => <div className="human-topology-row l3-row" key={index}>
    <Node kind="edge" title={`EdgeConnect ${index + 1}`} detail="Red LAN / equipo Edge" /><Connector />
    <Node kind="interface" title={link.lan || 'Puerto LAN'} detail="LAN hacia Engine" /><Connector />
    <div className="vlan-node"><Cable size={20} /><strong>{link.lanMode === 'access' ? 'Acceso LAN' : 'VLANs LAN'}</strong><div>{vlanLabels(link).map(label => <span key={label}>{label}</span>)}{link.lanMode === 'vlan' && link.vlans > 8 && <span>+{link.vlans - 8}</span>}</div></div><Connector />
    <Node kind="engine" title="Engine / L3" detail={link.wanMode === 'manual' ? 'Ruta WAN manual' : 'Ruta WAN por DHCP'} /><Connector />
    <Node kind="interface" title={link.wan || 'Salida WAN'} detail="Salida a Internet" /><Connector />
    <Node kind="isp" title="Conexión a ISP" detail="Internet" />
  </div>)}</div>
}

// Selecciona el diagrama correspondiente a la topología y vista elegidas.
export function TopologyDiagram({ config, view }: Props) {
  if (view === 'technical') return <TechnicalDiagram config={config} />
  return config.topology === 'bridge' ? <HumanBridge config={config} /> : <HumanL3 config={config} />
}
