import { useLayoutEffect, type RefObject } from 'react'

export type Locale = 'es' | 'en' | 'pt'

type Catalog = Record<string, string>

const en: Catalog = {
  'Acceso seguro': 'Secure access', 'Plano de control protegido': 'Protected control plane', 'Usuario': 'User', 'Clave heredada': 'Legacy key',
  'Contraseña': 'Password', 'Iniciar sesión': 'Sign in', 'Clave API de instalación': 'Installation API key', 'Ingresar con clave': 'Sign in with key',
  'Configurar': 'Configure', 'Topología': 'Topology', 'Operación': 'Operations', 'Tiempo real': 'Live view', 'PCAP': 'PCAP', 'Recuperación': 'Recovery',
  'Doctor': 'Doctor', 'Telegram': 'Telegram', 'Auditoría': 'Audit', 'Acceso': 'Access', 'Sistema': 'System', 'Apariencia': 'Appearance',
  'Actualizar estado': 'Refresh status', 'Cerrar sesión': 'Sign out', 'protegido': 'protected', 'conectando': 'connecting',
  'Estado efectivo': 'Effective state', 'Configuración actual': 'Current configuration', 'Activa': 'Active', 'Modificar esta configuración': 'Edit this configuration',
  'Todavía no existe una configuración activa.': 'There is no active configuration yet.', 'Historial reutilizable': 'Reusable history',
  'Configuraciones guardadas': 'Saved configurations', 'Usar como borrador': 'Use as draft', 'WAN por DHCP': 'WAN via DHCP',
  'Diagnóstico estructurado': 'Structured diagnostics', 'Correctos': 'Healthy', 'Advertencias': 'Warnings', 'Errores': 'Errors', 'Estado': 'Status',
  'Ejecutar nuevamente': 'Run again', 'Exportar soporte': 'Export support', 'Reiniciar': 'Restart', 'Ejecutando diagnóstico...': 'Running diagnostics...',
  'Canal oficial': 'Official channel', 'Actualizaciones': 'Updates', 'Buscar versiones': 'Check releases', 'Instalada': 'Installed',
  'Última pública': 'Latest public', 'Última estable': 'Latest stable', 'Versión a instalar': 'Version to install', 'Confirmación': 'Confirmation',
  'Aplicar actualización': 'Apply update', 'Proyecto': 'Project', 'Créditos': 'Credits', 'Repositorio oficial': 'Official repository',
  'Apoya WAN_SIM': 'Support WAN_SIM', 'Contactar': 'Contact',
  'Actualización': 'Refresh', 'Tráfico agregado': 'Aggregate traffic', 'Enlaces degradados': 'Degraded links', 'Interfaces visibles': 'Visible interfaces',
  'Sólo visual': 'Read-only view', 'Telemetría en tiempo real': 'Real-time telemetry', 'Esperando telemetría del agente.': 'Waiting for agent telemetry.',
  'Netem activo': 'Active Netem', 'Interfaces afectadas': 'Affected interfaces', 'No hay degradación aplicada.': 'No degradation is applied.',
  'Enlace sin degradación': 'Link without degradation',
  'Publicación segura': 'Secure publishing', 'Certificado HTTPS': 'HTTPS certificate', 'Certificado con error': 'Certificate error',
  'Certificado instalado': 'Certificate installed', 'Sin certificado instalado': 'No certificate installed', 'Modo': 'Mode', 'Vence': 'Expires',
  'Carga y normalización': 'Upload and normalization', 'Instalar certificado': 'Install certificate', 'Formato': 'Format',
  'Certificado': 'Certificate', 'Clave privada': 'Private key', 'Contraseña de la clave o contenedor, si aplica': 'Key or container password, if required',
  'Validar e instalar': 'Validate and install',
  'Identidad visual': 'Visual identity', 'Personalización': 'Customization', 'Nombre del panel': 'Panel name', 'Tipografía': 'Typeface',
  'Humanista': 'Humanist', 'Técnica': 'Technical', 'Monoespaciada': 'Monospace', 'Vista previa': 'Preview',
  'La atribución permanece visible con cualquier identidad visual.': 'Attribution remains visible with every visual identity.',
  'Restaurar valores': 'Restore defaults', 'Guardar apariencia': 'Save appearance', 'Imagen de marca': 'Brand image', 'Eliminar imagen': 'Remove image',
  'Autodetección segura': 'Secure autodetection', 'Bot de Telegram': 'Telegram bot', 'Token del bot': 'Bot token', 'Permiso': 'Permission',
  'Sólo lectura': 'Read only', 'Operación / Netem': 'Operations / Netem', 'Administración': 'Administration',
  'URL pública HTTPS, opcional y avanzada': 'Public HTTPS URL, optional and advanced', 'Déjala vacía para usar polling automático en Ubuntu.': 'Leave it empty to use automatic polling on Ubuntu.',
  'Detectar': 'Detect', 'Crear bot': 'Create bot', 'Menú: estado, interfaces y degradación': 'Menu: status, interfaces and degradation',
  'Bots conectados': 'Connected bots', 'Nombre': 'Name', 'Chats detectados': 'Detected chats', 'Rol': 'Role', 'Recepción': 'Transport',
  'Polling automático': 'Automatic polling', 'Usar polling': 'Use polling', 'Probar menú': 'Test menu', 'Deshabilitar': 'Disable', 'Habilitar': 'Enable',
  'Sin bots configurados': 'No bots configured', 'habilitado': 'enabled', 'deshabilitado': 'disabled',
  'Diagnóstico de paquetes': 'Packet diagnostics', 'Nueva captura PCAP': 'New PCAP capture', 'Interfaz': 'Interface', 'Seleccionar': 'Select',
  'Filtro': 'Filter', 'RAW, todo el tráfico': 'RAW, all traffic', 'Dirección IP': 'IP address', 'Red CIDR': 'CIDR network', 'Puerto': 'Port',
  'Protocolo': 'Protocol', 'Duración': 'Duration', 'Límite': 'Limit', '30 segundos': '30 seconds', '1 minuto': '1 minute',
  '5 minutos': '5 minutes', '15 minutos': '15 minutes', '1 hora': '1 hour', 'Iniciar captura': 'Start capture',
  'Retención: 7 días': 'Retention: 7 days', 'Archivos disponibles': 'Available files', 'Actualizar capturas': 'Refresh captures',
  'Detener': 'Stop', 'Descargar': 'Download', 'Eliminar PCAP': 'Delete PCAP', 'No hay capturas almacenadas.': 'No captures stored.',
  'Interfaces': 'Interfaces', 'Leases DHCP': 'DHCP leases', 'Servicios activos': 'Active services', 'Configuración activa': 'Active configuration',
  'Sí': 'Yes', 'No': 'No', 'Enlaces': 'Links', 'Interfaces y tráfico': 'Interfaces and traffic', 'IPv4': 'IPv4', 'Entrada': 'Inbound',
  'Salida': 'Outbound', 'BW actual': 'Current BW', 'Acción': 'Action', 'Elegir': 'Choose',
  'Sin interfaces disponibles desde el agente': 'No interfaces available from the agent', 'Degradación': 'Degradation', 'SIN DEGRADACIÓN': 'NO DEGRADATION',
  'Selecciona interfaz': 'Select an interface', 'No hay un perfil Netem activo.': 'No active Netem profile.', 'Pérdida %': 'Loss %',
  'Latencia': 'Latency', 'Pérdida': 'Loss', 'Aplicar': 'Apply', 'Servicios': 'Services', 'Daemons': 'Daemons', 'Asignaciones': 'Assignments',
  'Sin asignaciones DHCP': 'No DHCP leases',
  'Centro de recuperación': 'Recovery center', 'Snapshots verificados': 'Verified snapshots', 'Respaldos del host': 'Host backups',
  'Restaurar': 'Restore', 'Eliminar': 'Delete', 'Verificado': 'Verified', 'SHA-256 válido': 'Valid SHA-256',
  'Control de acceso': 'Access control', 'Nuevo usuario': 'New user', 'Usuarios': 'Users', 'Crear usuario': 'Create user',
  'Cambiar contraseña': 'Change password', 'Contraseña actual': 'Current password', 'Nueva contraseña': 'New password', 'Guardar contraseña': 'Save password',
  'Despliegues': 'Deployments', 'Sin despliegues registrados': 'No deployments recorded', 'Rollback': 'Rollback', 'Detalles': 'Details',
  'Borrado irreversible': 'Irreversible deletion', 'Purgar configuración e historial': 'Purge configuration and history', 'Confirmación exacta': 'Exact confirmation',
  'Cancelar': 'Cancel', 'Purgar': 'Purge', 'Modo host': 'Host mode', 'Confirmar cambios reales': 'Confirm real changes',
  'Confirmación del cambio': 'Change confirmation', 'Confirmación de riesgo': 'Risk confirmation', 'Aplicar cambios': 'Apply changes',
  'Español': 'Spanish', 'Inglés': 'English', 'Portugués': 'Portuguese', 'Idioma': 'Language',
  'Vista técnica': 'Technical view', 'Vista humana': 'Human view', 'Vista de topología': 'Topology view',
  'Tráfico en foco': 'Focused traffic', 'Filtro local de visualización': 'Local visibility filter',
  'Foco de interfaces': 'Interface focus', 'Al abrir, WAN_SIM muestra las interfaces usadas por la topología activa. Este filtro no cambia el diseño ni el tráfico del host.': 'WAN_SIM initially shows interfaces used by the active topology. This filter does not change the design or host traffic.',
  'Usar interfaces del diseño': 'Use topology interfaces', 'Mostrar todas': 'Show all', 'Sólo degradadas': 'Degraded only', 'seleccionadas': 'selected',
  'Disponible': 'Available', 'Fuera del foco': 'Outside focus', 'Selecciona al menos una interfaz para mostrar telemetría.': 'Select at least one interface to show telemetry.',
  'DEGRADACIÓN ACTIVA': 'ACTIVE DEGRADATION', 'La gráfica corresponde a un enlace bajo Netem.': 'The chart represents a link under Netem.',
  'Versión recomendable': 'Recommended version', 'Qué cambia o se pierde': 'What changes or is unavailable', 'Retorno seguro': 'Safe return', 'Ventaja de elegirla': 'Why choose it',
  'RECOMENDADA PARA PRODUCCIÓN': 'RECOMMENDED FOR PRODUCTION', 'VERSIÓN DE EVALUACIÓN / HISTÓRICA': 'EVALUATION / HISTORICAL VERSION',
}

const pt: Catalog = {
  'Acceso seguro': 'Acesso seguro', 'Plano de control protegido': 'Plano de controle protegido', 'Usuario': 'Usuário', 'Clave heredada': 'Chave legada',
  'Contraseña': 'Senha', 'Iniciar sesión': 'Entrar', 'Clave API de instalación': 'Chave API de instalação', 'Ingresar con clave': 'Entrar com chave',
  'Configurar': 'Configurar', 'Topología': 'Topologia', 'Operación': 'Operação', 'Tiempo real': 'Tempo real', 'Recuperación': 'Recuperação',
  'Doctor': 'Diagnóstico', 'Auditoría': 'Auditoria', 'Acceso': 'Acesso', 'Sistema': 'Sistema', 'Apariencia': 'Aparência',
  'Actualizar estado': 'Atualizar estado', 'Cerrar sesión': 'Sair', 'protegido': 'protegido', 'conectando': 'conectando',
  'Estado efectivo': 'Estado efetivo', 'Configuración actual': 'Configuração atual', 'Activa': 'Ativa', 'Modificar esta configuración': 'Modificar esta configuração',
  'Todavía no existe una configuración activa.': 'Ainda não existe uma configuração ativa.', 'Historial reutilizable': 'Histórico reutilizável',
  'Configuraciones guardadas': 'Configurações salvas', 'Usar como borrador': 'Usar como rascunho', 'WAN por DHCP': 'WAN por DHCP',
  'Diagnóstico estructurado': 'Diagnóstico estruturado', 'Correctos': 'Corretos', 'Advertencias': 'Avisos', 'Errores': 'Erros', 'Estado': 'Estado',
  'Ejecutar nuevamente': 'Executar novamente', 'Exportar soporte': 'Exportar suporte', 'Reiniciar': 'Reiniciar', 'Ejecutando diagnóstico...': 'Executando diagnóstico...',
  'Canal oficial': 'Canal oficial', 'Actualizaciones': 'Atualizações', 'Buscar versiones': 'Buscar versões', 'Instalada': 'Instalada',
  'Última pública': 'Última pública', 'Última estable': 'Última estável', 'Versión a instalar': 'Versão a instalar', 'Confirmación': 'Confirmação',
  'Aplicar actualización': 'Aplicar atualização', 'Proyecto': 'Projeto', 'Créditos': 'Créditos', 'Repositorio oficial': 'Repositório oficial',
  'Apoya WAN_SIM': 'Apoie o WAN_SIM', 'Contactar': 'Contato',
  'Actualización': 'Atualização', 'Tráfico agregado': 'Tráfego agregado', 'Enlaces degradados': 'Links degradados', 'Interfaces visibles': 'Interfaces visíveis',
  'Sólo visual': 'Somente visual', 'Telemetría en tiempo real': 'Telemetria em tempo real', 'Esperando telemetría del agente.': 'Aguardando telemetria do agente.',
  'Netem activo': 'Netem ativo', 'Interfaces afectadas': 'Interfaces afetadas', 'No hay degradación aplicada.': 'Não há degradação aplicada.',
  'Enlace sin degradación': 'Link sem degradação',
  'Publicación segura': 'Publicação segura', 'Certificado HTTPS': 'Certificado HTTPS', 'Certificado con error': 'Certificado com erro',
  'Certificado instalado': 'Certificado instalado', 'Sin certificado instalado': 'Sem certificado instalado', 'Modo': 'Modo', 'Vence': 'Expira',
  'Carga y normalización': 'Upload e normalização', 'Instalar certificado': 'Instalar certificado', 'Formato': 'Formato',
  'Certificado': 'Certificado', 'Clave privada': 'Chave privada', 'Contraseña de la clave o contenedor, si aplica': 'Senha da chave ou contêiner, se aplicável',
  'Validar e instalar': 'Validar e instalar',
  'Identidad visual': 'Identidade visual', 'Personalización': 'Personalização', 'Nombre del panel': 'Nome do painel', 'Tipografía': 'Tipografia',
  'Humanista': 'Humanista', 'Técnica': 'Técnica', 'Monoespaciada': 'Monoespaçada', 'Vista previa': 'Prévia',
  'La atribución permanece visible con cualquier identidad visual.': 'A atribuição permanece visível com qualquer identidade visual.',
  'Restaurar valores': 'Restaurar padrões', 'Guardar apariencia': 'Salvar aparência', 'Imagen de marca': 'Imagem da marca', 'Eliminar imagen': 'Remover imagem',
  'Autodetección segura': 'Autodetecção segura', 'Bot de Telegram': 'Bot do Telegram', 'Token del bot': 'Token do bot', 'Permiso': 'Permissão',
  'Sólo lectura': 'Somente leitura', 'Operación / Netem': 'Operação / Netem', 'Administración': 'Administração',
  'URL pública HTTPS, opcional y avanzada': 'URL HTTPS pública, opcional e avançada', 'Déjala vacía para usar polling automático en Ubuntu.': 'Deixe vazio para usar polling automático no Ubuntu.',
  'Detectar': 'Detectar', 'Crear bot': 'Criar bot', 'Menú: estado, interfaces y degradación': 'Menu: estado, interfaces e degradação',
  'Bots conectados': 'Bots conectados', 'Nombre': 'Nome', 'Chats detectados': 'Chats detectados', 'Rol': 'Função', 'Recepción': 'Recepção',
  'Polling automático': 'Polling automático', 'Usar polling': 'Usar polling', 'Probar menú': 'Testar menu', 'Deshabilitar': 'Desabilitar', 'Habilitar': 'Habilitar',
  'Sin bots configurados': 'Nenhum bot configurado', 'habilitado': 'habilitado', 'deshabilitado': 'desabilitado',
  'Diagnóstico de paquetes': 'Diagnóstico de pacotes', 'Nueva captura PCAP': 'Nova captura PCAP', 'Interfaz': 'Interface', 'Seleccionar': 'Selecionar',
  'Filtro': 'Filtro', 'RAW, todo el tráfico': 'RAW, todo o tráfego', 'Dirección IP': 'Endereço IP', 'Red CIDR': 'Rede CIDR', 'Puerto': 'Porta',
  'Protocolo': 'Protocolo', 'Duración': 'Duração', 'Límite': 'Limite', '30 segundos': '30 segundos', '1 minuto': '1 minuto',
  '5 minutos': '5 minutos', '15 minutos': '15 minutos', '1 hora': '1 hora', 'Iniciar captura': 'Iniciar captura',
  'Retención: 7 días': 'Retenção: 7 dias', 'Archivos disponibles': 'Arquivos disponíveis', 'Actualizar capturas': 'Atualizar capturas',
  'Detener': 'Parar', 'Descargar': 'Baixar', 'Eliminar PCAP': 'Excluir PCAP', 'No hay capturas almacenadas.': 'Não há capturas armazenadas.',
  'Interfaces': 'Interfaces', 'Leases DHCP': 'Leases DHCP', 'Servicios activos': 'Serviços ativos', 'Configuración activa': 'Configuração ativa',
  'Sí': 'Sim', 'No': 'Não', 'Enlaces': 'Links', 'Interfaces y tráfico': 'Interfaces e tráfego', 'Entrada': 'Entrada', 'Salida': 'Saída',
  'BW actual': 'BW atual', 'Acción': 'Ação', 'Elegir': 'Escolher',
  'Sin interfaces disponibles desde el agente': 'Sem interfaces disponíveis no agente', 'Degradación': 'Degradação', 'SIN DEGRADACIÓN': 'SEM DEGRADAÇÃO',
  'Selecciona interfaz': 'Selecione a interface', 'No hay un perfil Netem activo.': 'Não há perfil Netem ativo.', 'Pérdida %': 'Perda %',
  'Latencia': 'Latência', 'Pérdida': 'Perda', 'Aplicar': 'Aplicar', 'Servicios': 'Serviços', 'Daemons': 'Daemons', 'Asignaciones': 'Atribuições',
  'Sin asignaciones DHCP': 'Sem leases DHCP',
  'Centro de recuperación': 'Centro de recuperação', 'Snapshots verificados': 'Snapshots verificados', 'Respaldos del host': 'Backups do host',
  'Restaurar': 'Restaurar', 'Eliminar': 'Excluir', 'Verificado': 'Verificado', 'SHA-256 válido': 'SHA-256 válido',
  'Control de acceso': 'Controle de acesso', 'Nuevo usuario': 'Novo usuário', 'Usuarios': 'Usuários', 'Crear usuario': 'Criar usuário',
  'Cambiar contraseña': 'Alterar senha', 'Contraseña actual': 'Senha atual', 'Nueva contraseña': 'Nova senha', 'Guardar contraseña': 'Salvar senha',
  'Despliegues': 'Implantações', 'Sin despliegues registrados': 'Sem implantações registradas', 'Rollback': 'Rollback', 'Detalles': 'Detalhes',
  'Borrado irreversible': 'Exclusão irreversível', 'Purgar configuración e historial': 'Purgar configuração e histórico', 'Confirmación exacta': 'Confirmação exata',
  'Cancelar': 'Cancelar', 'Purgar': 'Purgar', 'Modo host': 'Modo host', 'Confirmar cambios reales': 'Confirmar alterações reais',
  'Confirmación del cambio': 'Confirmação da alteração', 'Confirmación de riesgo': 'Confirmação de risco', 'Aplicar cambios': 'Aplicar alterações',
  'Español': 'Espanhol', 'Inglés': 'Inglês', 'Portugués': 'Português', 'Idioma': 'Idioma',
  'Vista técnica': 'Visão técnica', 'Vista humana': 'Visão humana', 'Vista de topología': 'Visão da topologia',
  'Tráfico en foco': 'Tráfego em foco', 'Filtro local de visualización': 'Filtro local de visualização',
  'Foco de interfaces': 'Foco das interfaces', 'Al abrir, WAN_SIM muestra las interfaces usadas por la topología activa. Este filtro no cambia el diseño ni el tráfico del host.': 'Ao abrir, o WAN_SIM mostra as interfaces usadas pela topologia ativa. Este filtro não altera o desenho nem o tráfego do host.',
  'Usar interfaces del diseño': 'Usar interfaces do desenho', 'Mostrar todas': 'Mostrar todas', 'Sólo degradadas': 'Somente degradadas', 'seleccionadas': 'selecionadas',
  'Disponible': 'Disponível', 'Fuera del foco': 'Fora do foco', 'Selecciona al menos una interfaz para mostrar telemetría.': 'Selecione pelo menos uma interface para mostrar a telemetria.',
  'DEGRADACIÓN ACTIVA': 'DEGRADAÇÃO ATIVA', 'La gráfica corresponde a un enlace bajo Netem.': 'O gráfico corresponde a um link sob Netem.',
  'Versión recomendable': 'Versão recomendada', 'Qué cambia o se pierde': 'O que muda ou fica indisponível', 'Retorno seguro': 'Retorno seguro', 'Ventaja de elegirla': 'Vantagem de escolhê-la',
  'RECOMENDADA PARA PRODUCCIÓN': 'RECOMENDADA PARA PRODUÇÃO', 'VERSIÓN DE EVALUACIÓN / HISTÓRICA': 'VERSÃO DE AVALIAÇÃO / HISTÓRICA',
}

const catalogs: Record<Locale, Catalog> = { es: {}, en, pt }
const textSources = new WeakMap<Text, string>()
const textRendered = new WeakMap<Text, string>()
const attributeSources = new WeakMap<Element, Map<string, string>>()
const translatedAttributes = ['placeholder', 'title', 'aria-label']

// Reduce el identificador de idioma a uno de los idiomas admitidos.
export function normalizeLocale(value: string | null | undefined): Locale {
  const language = (value || '').toLowerCase().split('-')[0]
  return language === 'en' || language === 'pt' ? language : 'es'
}

// Elige el idioma inicial según la preferencia guardada y el navegador.
export function initialLocale(): Locale {
  return normalizeLocale(window.localStorage.getItem('wansim-locale') || navigator.language)
}

// Obtiene la etiqueta regional usada para formatear fechas y números.
export function localeTag(locale: Locale) { return locale === 'en' ? 'en-US' : locale === 'pt' ? 'pt-BR' : 'es-MX' }

// Busca la traducción de un texto para el idioma seleccionado.
function translate(source: string, locale: Locale) {
  if (locale === 'es') return source
  const exact = catalogs[locale][source]
  if (exact) return exact
  const trimmed = source.trim()
  const translated = catalogs[locale][trimmed]
  return translated ? source.replace(trimmed, translated) : source
}

// Recorre el árbol DOM y traduce sus textos y atributos visibles.
function translateTree(root: ParentNode, locale: Locale) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  let node = walker.nextNode() as Text | null
  while (node) {
    const previous = textRendered.get(node)
    if (!textSources.has(node) || (previous !== undefined && node.data !== previous)) textSources.set(node, node.data)
    const rendered = translate(textSources.get(node) ?? node.data, locale)
    textRendered.set(node, rendered)
    if (node.data !== rendered) node.data = rendered
    node = walker.nextNode() as Text | null
  }
  const elements = root instanceof Element ? [root, ...root.querySelectorAll('*')] : [...root.querySelectorAll('*')]
  for (const element of elements) {
    const sources = attributeSources.get(element) ?? new Map<string, string>()
    attributeSources.set(element, sources)
    for (const attribute of translatedAttributes) {
      const current = element.getAttribute(attribute)
      if (current === null) continue
      if (!sources.has(attribute)) sources.set(attribute, current)
      const rendered = translate(sources.get(attribute) ?? current, locale)
      if (current !== rendered) element.setAttribute(attribute, rendered)
    }
  }
}

// Aplica el idioma y observa cambios posteriores en el contenido de la página.
export function usePageTranslation(root: RefObject<HTMLElement | null>, locale: Locale) {
  useLayoutEffect(() => {
    const element = root.current
    if (!element) return
    document.documentElement.lang = localeTag(locale)
    window.localStorage.setItem('wansim-locale', locale)
    translateTree(element, locale)
    const observer = new MutationObserver(mutations => {
      for (const mutation of mutations) {
        if (mutation.type === 'characterData') translateTree(mutation.target.parentNode ?? element, locale)
        else if (mutation.type === 'attributes') translateTree(mutation.target as Element, locale)
        else mutation.addedNodes.forEach(node => { if (node instanceof Element || node instanceof DocumentFragment) translateTree(node, locale); else if (node.parentNode) translateTree(node.parentNode, locale) })
      }
    })
    observer.observe(element, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: translatedAttributes })
    return () => observer.disconnect()
  }, [root, locale])
}
