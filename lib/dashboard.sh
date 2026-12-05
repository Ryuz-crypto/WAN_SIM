#!/usr/bin/env bash
# Generación del dashboard Flask (wansim_dashboard.py) a partir de la plantilla Python.

# Genera el programa del panel web con sus rutas, plantillas y controles de red.
generate_dashboard() {
# SECCIÓN 6.1C: Generación del Script Python
# -----------------------------------------
log_message "INFO" "Generando script Python para el Dashboard Flask..."

# Generar archivo wansim_dashboard.py
log_message "DEBUG" "Generando $WANSIM_DASHBOARD..."
if [ -f "$WANSIM_DASHBOARD" ]; then
    log_message "INFO" "Eliminando $WANSIM_DASHBOARD existente..."
    if shred -u "$WANSIM_DASHBOARD" 2>/dev/null || rm -f "$WANSIM_DASHBOARD" 2>/dev/null; then
        log_message "OK" "Eliminado $WANSIM_DASHBOARD"
    else
        log_message "ERROR" "No se pudo eliminar $WANSIM_DASHBOARD"
        exit 1
    fi
fi

# Crear el archivo Python con el dashboard Flask
cat > "$WANSIM_DASHBOARD" <<'EOF'
#!/usr/bin/env python3
import os, re, json, logging, subprocess, threading, sys, time, shlex, ipaddress
import requests
from flask import Flask, request, render_template_string, redirect, url_for, flash, jsonify
logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(message)s', handlers=[logging.StreamHandler(sys.stdout)])
logger=logging.getLogger(__name__)
try:
    from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
    from telegram.ext import Updater, CommandHandler, CallbackQueryHandler, ConversationHandler, MessageHandler, Filters
except ImportError as e:
    logger.error(f"Telegram no disponible: {e}"); Updater=None
app=Flask(__name__)
app.secret_key=os.environ.get('WANSIM_SECRET_KEY','ryuz-wansim-local-secret')
app.config['PORT']=int(__DASHBOARD_PORT__)
NETEM_STATE_FILE='__NETEM_STATE_FILE__'
# Decodifica un literal JSON y devuelve el valor de reserva si no es válido.
def load_json_literal(raw, fallback):
    try:
        return json.loads(raw)
    except Exception as e:
        logger.error(f"JSON inválido inyectado en dashboard: {e}. Valor recibido: {raw[:200]}")
        return fallback
CONTROL_INTERFACES=load_json_literal(__PYTHON_VLAN_LIST_LITERAL__, [])
VLAN_INTERFACES=CONTROL_INTERFACES
INTERFACE_META=load_json_literal(__PYTHON_INTERFACE_META_LITERAL__, {})
TELEGRAM_TOKEN=__TELEGRAM_TOKEN_LITERAL__
TELEGRAM_CHAT_ID=__TELEGRAM_CHAT_ID_LITERAL__
TELEGRAM_ENABLED=bool(int(__TELEGRAM_ENABLED__))
HTTPS_ENABLED=bool(int(__HTTPS_ENABLED__))
TLS_CERT_FILE=__TLS_CERT_FILE_LITERAL__
TLS_KEY_FILE=__TLS_KEY_FILE_LITERAL__
TLS_DIR=__TLS_DIR_LITERAL__
TLS_ENABLE_FILE=__TLS_ENABLE_FILE_LITERAL__
CONFIG_FILE=__CONFIG_FILE_LITERAL__
PREBETA_STATE_FILE=__PREBETA_STATE_FILE_LITERAL__
DHCP_SERVICE=__DHCP_SERVICE_LITERAL__
DHCP_DEFAULT_FILE=__DHCP_DEFAULT_FILE_LITERAL__
IPTABLES_SAVE_FILE=__IPTABLES_SAVE_FILE_LITERAL__
TOPOLOGY_MODE=__TOPOLOGY_MODE_LITERAL__
CURRENT_USER_NAME=__CURRENT_USER_LITERAL__
# Comprueba si están disponibles los archivos necesarios para servir el panel por HTTPS.
def tls_is_ready():
    if not (TLS_CERT_FILE and TLS_KEY_FILE and TLS_ENABLE_FILE):
        return False
    if not (os.path.exists(TLS_ENABLE_FILE) and os.path.exists(TLS_CERT_FILE) and os.path.exists(TLS_KEY_FILE)):
        return False
    try:
        import ssl
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(TLS_CERT_FILE,TLS_KEY_FILE)
        return True
    except Exception as e:
        logger.error(f'TLS no valido: {e}')
        return False
HTTPS_ENABLED=HTTPS_ENABLED or tls_is_ready()
# Valida el nombre de interfaz antes de utilizarlo en un comando.
def iface_ok(i):
    if not re.match(r'^[A-Za-z0-9_.:@-]+$', i or ''): raise ValueError(f'Interfaz inválida: {i}')
    return i
# Ejecuta un comando del panel con tiempo límite y recoge su salida.
def run(cmd):
    try:
        r=subprocess.run(cmd,shell=True,capture_output=True,text=True,timeout=10)
        return r.returncode==0,(r.stdout or r.stderr or '')
    except Exception as e: return False,str(e)
# Protege un argumento antes de incorporarlo a una orden de shell.
def q(value):
    return shlex.quote(str(value))
# Ejecuta una orden con el plazo indicado y recoge el resultado para el panel.
def run_shell(cmd, timeout=30):
    try:
        r=subprocess.run(cmd,shell=True,capture_output=True,text=True,timeout=timeout)
        return r.returncode==0,(r.stdout or r.stderr or '')
    except Exception as e:
        return False,str(e)
# Registra el resultado de un paso y trata los fallos según su carácter crítico.
def action_step(actions, label, cmd, critical=True, timeout=30):
    ok,out=run_shell(cmd,timeout=timeout)
    item={'ok':ok,'label':label,'cmd':cmd,'output':(out or '').strip()[-700:]}
    actions.append(item)
    if critical and not ok:
        raise RuntimeError(f'{label}: {item["output"] or "sin salida"}')
    return ok,out
# Extrae los parámetros de emulación de la salida de tc qdisc.
def parse_qdisc(out):
    d=j=l=0.0
    m=re.search(r'delay\s+(\d+\.?\d*)ms\s*(\d+\.?\d*)ms',out,re.I)
    if m: d=float(m.group(1)); j=float(m.group(2))
    else:
        m=re.search(r'delay\s+(\d+\.?\d*)ms',out,re.I)
        if m: d=float(m.group(1))
    m=re.search(r'loss\s+(\d+\.?\d*)%',out,re.I)
    if m: l=float(m.group(1))
    return {'delay':d,'jitter':j,'loss':l}
# Lee los contadores de tráfico de la interfaz.
def traffic(i):
    try:
        i=iface_ok(i); r=subprocess.run(f'ifstat -i {i} 0.1 1',shell=True,capture_output=True,text=True,timeout=5)
        lines=[x for x in r.stdout.splitlines() if x.strip()]
        vals=lines[-1].split() if len(lines)>=2 else []
        kin=float(vals[0]) if len(vals)>1 and vals[0].replace('.','',1).isdigit() else 0.0
        kout=float(vals[1]) if len(vals)>1 and vals[1].replace('.','',1).isdigit() else 0.0
    except Exception: kin=kout=0.0
    return {'kbps_in':kin,'kbps_out':kout,'mbps_in':kin/1000,'mbps_out':kout/1000,'kb_in':kin/8,'kb_out':kout/8,'mb_in':kin/8000,'mb_out':kout/8000}
# Agrupa el tráfico y los parámetros de emulación de las interfaces controladas.
def collect():
    s={}
    for i in CONTROL_INTERFACES:
        ok,out=run(f'tc qdisc show dev {iface_ok(i)}'); s[i]=parse_qdisc(out) if ok else {'delay':0,'jitter':0,'loss':0}
        s[i].update(traffic(i)); meta=INTERFACE_META.get(i,{}) if isinstance(INTERFACE_META,dict) else {}
        s[i].update({
            'label':meta.get('label',i),
            'bridge':meta.get('bridge',''),
            'role':meta.get('role',''),
            'peer':meta.get('peer',''),
            'mac':meta.get('mac',''),
            'wan':meta.get('wan',''),
            'lan':meta.get('lan',''),
            'wan_private':meta.get('wan_private',''),
            'wan_public':meta.get('wan_public',''),
            'wan_bw':meta.get('wan_bw',''),
            'subnet':meta.get('subnet',''),
            'lan_mac':meta.get('lan_mac',''),
            'wan_addr_mode':meta.get('wan_addr_mode',''),
            'wan_cidr':meta.get('wan_cidr',''),
            'wan_gateway':meta.get('wan_gateway','')
        })
    return s
# Convierte la entrada en un número y comprueba sus límites.
def to_number(value, name, min_value=0.0, max_value=None):
    try:
        text=str(value).strip().replace(',', '.')
        number=float(text)
    except Exception:
        raise ValueError(f'{name} debe ser numérico')
    if number < min_value:
        raise ValueError(f'{name} debe ser mayor o igual a {min_value}')
    if max_value is not None and number > max_value:
        raise ValueError(f'{name} debe ser menor o igual a {max_value}')
    return number

# Formatea el número para utilizarlo en los parámetros de tc.
def tc_num(value):
    value=float(value)
    if value.is_integer():
        return str(int(value))
    return (f'{value:.3f}').rstrip('0').rstrip('.')

# Lee los parámetros de emulación guardados por interfaz.
def load_netem_state():
    try:
        with open(NETEM_STATE_FILE, 'r', encoding='utf-8') as f:
            data=json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}

# Persiste retardo, variación y pérdida para la interfaz.
def save_netem_state(iface, delay, jitter, loss):
    try:
        data=load_netem_state()
        data[iface]={'delay':float(delay),'jitter':float(jitter),'loss':float(loss)}
        tmp=NETEM_STATE_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, NETEM_STATE_FILE)
        return True
    except Exception as e:
        logger.error(f'No se pudo guardar estado netem para {iface}: {e}')
        return False

# Elimina del estado persistente la emulación asociada a la interfaz.
def remove_netem_state(iface):
    try:
        data=load_netem_state()
        if iface in data:
            data.pop(iface, None)
            tmp=NETEM_STATE_FILE + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, NETEM_STATE_FILE)
    except Exception as e:
        logger.error(f'No se pudo limpiar estado netem para {iface}: {e}')

# Retira la disciplina de cola y borra los parámetros guardados para la interfaz.
def clear_netem(i):
    i=iface_ok(i)
    ok,out=run(f'sudo tc qdisc del dev {i} root 2>/dev/null || true')
    remove_netem_state(i)
    return True,out

# Aplica los parámetros de latencia, variación y pérdida a la interfaz seleccionada.
def apply_netem(i,d,j,l):
    i=iface_ok(i)
    d=to_number(d,'delay',0.0)
    j=to_number(j,'jitter',0.0)
    l=to_number(l,'pérdida',0.0,100.0)
    if d==0 and j==0 and l==0:
        return clear_netem(i)

    parts=[]
    if d>0 or j>0:
        parts.append(f'delay {tc_num(d)}ms')
        if j>0:
            parts.append(f'{tc_num(j)}ms')
    if l>0:
        parts.append(f'loss {tc_num(l)}%')

    cmd=f'sudo tc qdisc replace dev {i} root netem ' + ' '.join(parts)
    ok,out=run(cmd)
    if ok:
        save_netem_state(i,d,j,l)
        verify_ok,verify_out=run(f'tc qdisc show dev {i}')
        return True, verify_out.strip() if verify_ok else 'OK'
    return False,out
if TELEGRAM_ENABLED and Updater:
    SELECT,DELAY,JITTER,LOSS=range(1,5)
    # Abre la conversación del bot y ofrece las interfaces disponibles.
    def start(update,ctx):
        if str(update.effective_chat.id)!=TELEGRAM_CHAT_ID: update.message.reply_text('Acceso no autorizado.'); return -1
        kb=[[InlineKeyboardButton((INTERFACE_META.get(i,{}).get('label',i))[:60],callback_data=f'select_{i}')] for i in CONTROL_INTERFACES]
        update.message.reply_text('Selecciona la interfaz:',reply_markup=InlineKeyboardMarkup(kb)); return SELECT
    # Procesa la selección de interfaz y ofrece los controles de emulación.
    def sel(update,ctx):
        q=update.callback_query; q.answer(); i=q.data.split('_',1)[1]
        if i not in CONTROL_INTERFACES: q.edit_message_text('Selección inválida.'); return -1
        ctx.user_data['iface']=i
        label=INTERFACE_META.get(i,{}).get("label",i)
        kb=[
            [InlineKeyboardButton('100ms',callback_data=f'quick|{i}|100|0|0'), InlineKeyboardButton('300ms',callback_data=f'quick|{i}|300|0|0'), InlineKeyboardButton('500ms',callback_data=f'quick|{i}|500|0|0')],
            [InlineKeyboardButton('Jitter 50',callback_data=f'quick|{i}|0|50|0'), InlineKeyboardButton('Jitter 100',callback_data=f'quick|{i}|0|100|0')],
            [InlineKeyboardButton('Loss 1%',callback_data=f'quick|{i}|0|0|1'), InlineKeyboardButton('Loss 5%',callback_data=f'quick|{i}|0|0|5'), InlineKeyboardButton('Loss 10%',callback_data=f'quick|{i}|0|0|10')],
            [InlineKeyboardButton('Manual',callback_data=f'manual|{i}'), InlineKeyboardButton('Reset',callback_data=f'quick|{i}|0|0|0')]
        ]
        q.edit_message_text(f'Interfaz {label}. Elige preset o modo manual:',reply_markup=InlineKeyboardMarkup(kb)); return DELAY
    # Aplica un perfil de emulación o inicia la entrada manual de parámetros.
    def quick(update,ctx):
        q=update.callback_query; q.answer()
        parts=q.data.split('|')
        if parts[0]=='manual':
            i=parts[1]; ctx.user_data['iface']=i
            q.edit_message_text(f'Interfaz {INTERFACE_META.get(i,{}).get("label",i)}. Delay/latencia ms:')
            return DELAY
        _,i,d,j,l=parts
        if i not in CONTROL_INTERFACES: q.edit_message_text('Interfaz inválida.'); return -1
        ok,out=apply_netem(i,d,j,l)
        label=INTERFACE_META.get(i,{}).get('label',i)
        q.edit_message_text(f'Aplicado preset en {label}: delay={d}ms jitter={j}ms pérdida={l}%. {out}' if ok else f'Error en {label}: {out}')
        return -1
    # Recoge la latencia de la conversación y solicita la variación.
    def setd(update,ctx):
        try: v=to_number(update.message.text,'delay',0.0)
        except Exception as e: update.message.reply_text(f'Número inválido para delay: {e}'); return DELAY
        ctx.user_data['delay']=v; update.message.reply_text('Jitter ms:'); return JITTER
    # Recoge la variación de latencia y solicita el porcentaje de pérdida.
    def setj(update,ctx):
        try: v=to_number(update.message.text,'jitter',0.0)
        except Exception as e: update.message.reply_text(f'Número inválido para jitter: {e}'); return JITTER
        ctx.user_data['jitter']=v; update.message.reply_text('Ruido/pérdida %:'); return LOSS
    # Recoge la pérdida y aplica los parámetros reunidos durante la conversación.
    def setl(update,ctx):
        try: l=to_number(update.message.text,'pérdida',0.0,100.0)
        except Exception as e: update.message.reply_text(f'Número inválido para pérdida: {e}'); return LOSS
        i=ctx.user_data['iface']
        d=ctx.user_data.get('delay',0)
        j=ctx.user_data.get('jitter',0)
        ok,out=apply_netem(i,d,j,l)
        label=INTERFACE_META.get(i,{}).get('label',i)
        if ok:
            update.message.reply_text(f'Aplicado en {label}: delay={tc_num(d)}ms, jitter={tc_num(j)}ms, pérdida={tc_num(l)}%. Verificación: {out}')
        else:
            update.message.reply_text(f'Error en {label}: {out}')
        return -1
    # Termina la conversación de configuración y lo comunica al chat.
    def cancel(update,ctx): update.message.reply_text('Cancelado.'); return -1
    # Inicia el sondeo del bot y registra sus manejadores de conversación.
    def bot():
        try:
            u=Updater(TELEGRAM_TOKEN,use_context=True); dp=u.dispatcher
            dp.add_handler(ConversationHandler(entry_points=[CommandHandler('start',start),CommandHandler('config',start)],states={SELECT:[CallbackQueryHandler(sel,pattern='^select_')],DELAY:[CallbackQueryHandler(quick,pattern='^(quick|manual)\\|'),MessageHandler(Filters.text & ~Filters.command,setd)],JITTER:[MessageHandler(Filters.text & ~Filters.command,setj)],LOSS:[MessageHandler(Filters.text & ~Filters.command,setl)]},fallbacks=[CommandHandler('cancel',cancel)]))
            u.start_polling(); u.idle()
        except Exception as e: logger.error(f'Telegram error: {e}')
    threading.Thread(target=bot,daemon=True).start()
if TELEGRAM_ENABLED and not Updater:
    TG_STATE={}
    # Envía una petición al método indicado de la API de Telegram.
    def tg_api(method, payload=None):
        url=f'https://api.telegram.org/bot{TELEGRAM_TOKEN}/{method}'
        try:
            r=requests.post(url,json=payload or {},timeout=15)
            if not r.ok: logger.error(f'Telegram API {method} fallo: {r.status_code} {r.text[:300]}')
            return r.ok, r.json() if r.text else {}
        except Exception as e:
            logger.error(f'Telegram API {method} error: {e}')
            return False, {}
    # Comprueba si el chat está autorizado para operar el bot.
    def tg_allowed(chat_id):
        return (not TELEGRAM_CHAT_ID) or str(chat_id)==str(TELEGRAM_CHAT_ID)
    # Busca la etiqueta legible de la interfaz para los mensajes.
    def tg_iface_label(i):
        return INTERFACE_META.get(i,{}).get('label',i) if isinstance(INTERFACE_META,dict) else i
    # Construye los botones de selección de interfaz.
    def tg_iface_keyboard():
        return {'inline_keyboard':[[{'text':tg_iface_label(i)[:60],'callback_data':f'select_{i}'}] for i in CONTROL_INTERFACES]}
    # Construye los botones de perfiles de emulación de la interfaz elegida.
    def tg_preset_keyboard(i):
        return {'inline_keyboard':[
            [{'text':'100ms','callback_data':f'quick|{i}|100|0|0'},{'text':'300ms','callback_data':f'quick|{i}|300|0|0'},{'text':'500ms','callback_data':f'quick|{i}|500|0|0'}],
            [{'text':'Jitter 50','callback_data':f'quick|{i}|0|50|0'},{'text':'Jitter 100','callback_data':f'quick|{i}|0|100|0'}],
            [{'text':'Loss 1%','callback_data':f'quick|{i}|0|0|1'},{'text':'Loss 5%','callback_data':f'quick|{i}|0|0|5'},{'text':'Loss 10%','callback_data':f'quick|{i}|0|0|10'}],
            [{'text':'Manual','callback_data':f'manual|{i}'},{'text':'Reset','callback_data':f'quick|{i}|0|0|0'}]
        ]}
    # Envía al chat un texto con su teclado opcional.
    def tg_send(chat_id, text, markup=None):
        payload={'chat_id':chat_id,'text':text}
        if markup: payload['reply_markup']=markup
        return tg_api('sendMessage',payload)
    # Actualiza el texto y los controles de un mensaje ya enviado.
    def tg_edit(chat_id, message_id, text, markup=None):
        payload={'chat_id':chat_id,'message_id':message_id,'text':text}
        if markup: payload['reply_markup']=markup
        return tg_api('editMessageText',payload)
    # Interpreta los mensajes de texto recibidos por el bot HTTP.
    def tg_handle_text(msg):
        chat_id=msg.get('chat',{}).get('id')
        text=(msg.get('text') or '').strip()
        if not tg_allowed(chat_id): tg_send(chat_id,'Acceso no autorizado.'); return
        if text in ('/start','/config','start','config'):
            TG_STATE.pop(str(chat_id),None)
            tg_send(chat_id,'Selecciona la interfaz:',tg_iface_keyboard()); return
        if text == '/cancel':
            TG_STATE.pop(str(chat_id),None)
            tg_send(chat_id,'Cancelado.'); return
        state=TG_STATE.get(str(chat_id))
        if not state:
            tg_send(chat_id,'Usa /start para seleccionar una interfaz.'); return
        try:
            if state.get('step')=='delay':
                state['delay']=to_number(text,'delay',0.0); state['step']='jitter'; tg_send(chat_id,'Jitter ms:'); return
            if state.get('step')=='jitter':
                state['jitter']=to_number(text,'jitter',0.0); state['step']='loss'; tg_send(chat_id,'Ruido/perdida %:'); return
            if state.get('step')=='loss':
                loss=to_number(text,'perdida',0.0,100.0)
                iface=state['iface']; delay=state.get('delay',0); jitter=state.get('jitter',0)
                ok,out=apply_netem(iface,delay,jitter,loss)
                label=tg_iface_label(iface)
                tg_send(chat_id, f'Aplicado en {label}: delay={tc_num(delay)}ms jitter={tc_num(jitter)}ms perdida={tc_num(loss)}%. {out}' if ok else f'Error en {label}: {out}')
                TG_STATE.pop(str(chat_id),None); return
        except Exception as e:
            tg_send(chat_id,f'Valor invalido: {e}')
    # Procesa la selección de un botón en el bot HTTP.
    def tg_handle_callback(cb):
        chat_id=cb.get('message',{}).get('chat',{}).get('id')
        msg_id=cb.get('message',{}).get('message_id')
        data=cb.get('data') or ''
        tg_api('answerCallbackQuery',{'callback_query_id':cb.get('id')})
        if not tg_allowed(chat_id): tg_edit(chat_id,msg_id,'Acceso no autorizado.'); return
        if data.startswith('select_'):
            iface=data.split('_',1)[1]
            if iface not in CONTROL_INTERFACES: tg_edit(chat_id,msg_id,'Seleccion invalida.'); return
            TG_STATE[str(chat_id)]={'iface':iface,'step':'preset'}
            tg_edit(chat_id,msg_id,f'Interfaz {tg_iface_label(iface)}. Elige preset o modo manual:',tg_preset_keyboard(iface)); return
        parts=data.split('|')
        if len(parts)>=2 and parts[0]=='manual':
            iface=parts[1]
            TG_STATE[str(chat_id)]={'iface':iface,'step':'delay'}
            tg_edit(chat_id,msg_id,f'Interfaz {tg_iface_label(iface)}. Delay/latencia ms:'); return
        if len(parts)==5 and parts[0]=='quick':
            _,iface,delay,jitter,loss=parts
            if iface not in CONTROL_INTERFACES: tg_edit(chat_id,msg_id,'Interfaz invalida.'); return
            ok,out=apply_netem(iface,delay,jitter,loss)
            label=tg_iface_label(iface)
            tg_edit(chat_id,msg_id,f'Aplicado preset en {label}: delay={delay}ms jitter={jitter}ms perdida={loss}%. {out}' if ok else f'Error en {label}: {out}')
    # Sondea Telegram por HTTP y distribuye mensajes y pulsaciones de botones.
    def tg_http_bot():
        offset=0
        while True:
            try:
                ok,data=tg_api('getUpdates',{'timeout':25,'offset':offset,'allowed_updates':['message','callback_query']})
                if ok:
                    for upd in data.get('result',[]):
                        offset=max(offset,upd.get('update_id',0)+1)
                        if 'message' in upd: tg_handle_text(upd['message'])
                        if 'callback_query' in upd: tg_handle_callback(upd['callback_query'])
                time.sleep(1)
            except Exception as e:
                logger.error(f'Telegram HTTP fallback error: {e}')
                time.sleep(5)
    threading.Thread(target=tg_http_bot,daemon=True).start()
TEMPLATE=r"""
<!doctype html><html lang='es'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Ryuz WAN Simulator</title><link href='https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css' rel='stylesheet'><script src='https://cdn.jsdelivr.net/npm/chart.js'></script><style>:root{--ryuz-green:#01a982;--ryuz-ink:#18212a;--ryuz-teal:#0b7f77;--ryuz-cyan:#00c8ff;--ryuz-purple:#614ad3;--ryuz-bg:#f4faf8}body{background:radial-gradient(circle at 15% 0%,rgba(1,169,130,.22),transparent 28%),linear-gradient(135deg,#f7fffc,#eef6ff 58%,#fff7fb);color:var(--ryuz-ink);min-height:100vh}.card{background:rgba(255,255,255,.94);border:1px solid rgba(1,169,130,.28);border-top:5px solid var(--ryuz-green);border-radius:8px;box-shadow:0 18px 42px rgba(24,33,42,.12)}.form-control,.form-select{background:#fff;color:var(--ryuz-ink);border:1px solid rgba(24,33,42,.18)}.btn-primary{background:var(--ryuz-green);border-color:var(--ryuz-green);color:#071512;font-weight:700}.btn-outline-light{border-color:var(--ryuz-green);color:var(--ryuz-ink);background:#fff}.btn-outline-light:hover{background:var(--ryuz-green);border-color:var(--ryuz-green);color:#071512}.output{background:#10251f;color:#dffcf3;padding:10px;border-radius:6px;white-space:pre-wrap}.chart-container{height:200px}.badge-soft{background:linear-gradient(135deg,var(--ryuz-green),var(--ryuz-cyan));color:#071512}details{background:#eefaf6;border:1px solid rgba(1,169,130,.24);border-radius:6px;padding:8px 10px;margin-top:10px}summary{cursor:pointer;color:var(--ryuz-teal);font-weight:700}</style></head><body><div class='container py-4'><h1 class='text-center'>Ryuz WAN Simulator</h1><p class='text-center'>L3/NAT y L2 Bridge por pares entrada/salida</p>{% with messages=get_flashed_messages(with_categories=true) %}{% for c,m in messages %}<div class='alert alert-{{c}}'>{{m}}</div>{% endfor %}{% endwith %}<div class='d-flex justify-content-center gap-2 mb-4 flex-wrap'><form method='post' action='{{url_for("configure")}}'><input type='hidden' name='action' value='reset_all'><button class='btn btn-primary'>Restablecer todas</button></form><a class='btn btn-outline-light' href='{{url_for("tls_settings")}}'>HTTPS</a><a class='btn btn-outline-light' href='{{url_for("prebeta")}}'>Pre-beta ReactUI</a><select id='unit' class='form-select w-auto' onchange='updateCharts()'><option value='mbps'>Mbps</option><option value='kbps'>Kbps</option><option value='mb'>MB/s</option><option value='kb'>KB/s</option></select></div><div class='row'>{% for i in interfaces %}<div class='col-md-6 col-lg-4 mb-4'><div class='card p-4 h-100'><h4>{{stats[i].label}}</h4><div>{% if stats[i].bridge %}<span class='badge badge-soft'>{{stats[i].bridge}}</span>{% endif %} {% if stats[i].role %}<span class='badge badge-soft'>{{stats[i].role}}</span>{% endif %}{% if stats[i].wan %}<span class='badge badge-soft'>WAN {{stats[i].wan}}</span>{% endif %}{% if stats[i].lan %}<span class='badge badge-soft'>LAN {{stats[i].lan}}</span>{% endif %}</div><details><summary>Detalles del enlace</summary><small>Interfaz: {{i}}{% if stats[i].subnet %}<br>Subred: {{stats[i].subnet}}{% endif %}{% if stats[i].wan_private %}<br>IP WAN privada: {{stats[i].wan_private}}{% endif %}{% if stats[i].wan_public %}<br>IP WAN pública: {{stats[i].wan_public}}{% endif %}{% if stats[i].wan_bw %}<br>BW estimado: {{stats[i].wan_bw}}{% endif %}{% if stats[i].peer %}<br>Peer: {{stats[i].peer}}{% endif %}{% if stats[i].mac %}<br>MAC WAN/Peer: {{stats[i].mac}}{% endif %}{% if stats[i].lan_mac %}<br>MAC LAN: {{stats[i].lan_mac}}{% endif %}</small></details><form method='post' action='{{url_for("configure")}}' class='mt-3'><input type='hidden' name='iface' value='{{i}}'><input type='hidden' name='action' value='apply'><label>Delay/latencia ms</label><input class='form-control' type='number' name='delay' step='.1' min='0' value='{{stats[i].delay}}'><label>Jitter ms</label><input class='form-control' type='number' name='jitter' step='.1' min='0' value='{{stats[i].jitter}}'><label>Ruido/Pérdida %</label><input class='form-control' type='number' name='loss' step='.1' min='0' max='100' value='{{stats[i].loss}}'><div class='mt-3 d-flex gap-2'><button class='btn btn-primary'>Aplicar</button><button class='btn btn-warning' onclick='this.form.elements["action"].value="reset"'>Restablecer</button></div></form><div class='mt-3 d-flex flex-wrap gap-1'>{% for label,d,j,l in quicks %}<form method='post' action='{{url_for("configure")}}'><input type='hidden' name='iface' value='{{i}}'><input type='hidden' name='action' value='apply'><input type='hidden' name='delay' value='{{d}}'><input type='hidden' name='jitter' value='{{j}}'><input type='hidden' name='loss' value='{{l}}'><button class='btn btn-outline-light btn-sm'>{{label}}</button></form>{% endfor %}</div><div class='chart-container mt-3'><canvas id='c{{loop.index}}'></canvas></div><pre class='output mt-2' id='o{{loop.index}}'></pre></div></div>{% endfor %}</div><div class='text-center'>Ryuz WAN Simulator - Versión __WANSIM_VERSION__</div></div><script>const data={{chart|safe}};let charts={};
// Redibuja los gráficos por interfaz con la unidad seleccionada.
function updateCharts(){let u=document.getElementById('unit').value;data.forEach((x,n)=>{let s=x.stats,vals=[s[u+'_in'],s[u+'_out'],s.delay,s.jitter,s.loss],id='c'+(n+1),ctx=document.getElementById(id);if(!ctx)return;if(charts[id]){charts[id].data.datasets[0].data=vals;charts[id].update()}else{charts[id]=new Chart(ctx.getContext('2d'),{type:'bar',data:{labels:['Entrada','Salida','Delay','Jitter','Ruido/Pérdida'],datasets:[{label:x.label,data:vals,borderWidth:1,backgroundColor:['#01a982','#00c8ff','#614ad3','#ffb000','#ff5a7a']}]},options:{responsive:true,maintainAspectRatio:false,scales:{y:{beginAtZero:true}}}})}document.getElementById('o'+(n+1)).innerText='WAN: '+(s.wan||'')+'\nLAN: '+(s.lan||'')+'\nSubred: '+(s.subnet||'')+'\nDelay: '+Number(s.delay).toFixed(1)+' ms\nJitter: '+Number(s.jitter).toFixed(1)+' ms\nRuido/Pérdida: '+Number(s.loss).toFixed(1)+' %\nEntrada: '+Number(s[u+'_in']).toFixed(2)+' '+u+'\nSalida: '+Number(s[u+'_out']).toFixed(2)+' '+u})}window.onload=updateCharts;</script></body></html>
"""

TLS_TEMPLATE=r"""
<!doctype html><html lang='es'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>HTTPS - Ryuz WAN Simulator</title><link href='https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css' rel='stylesheet'><style>body{background:linear-gradient(135deg,#f7fffc,#eef6ff);color:#18212a;min-height:100vh}.panel{background:#fff;border:1px solid rgba(1,169,130,.24);border-top:5px solid #01a982;border-radius:8px;padding:24px;box-shadow:0 18px 42px rgba(24,33,42,.12)}.form-control,.form-select{background:#fff;color:#18212a;border:1px solid rgba(24,33,42,.18)}.form-select option{color:#111}.btn-primary{background:#01a982;border-color:#01a982;color:#071512;font-weight:700}.btn-outline-light{border-color:#01a982;color:#18212a;background:#fff}.btn-outline-light:hover{background:#01a982;color:#071512}</style></head><body><div class='container py-4'><div class='d-flex justify-content-between align-items-center mb-3'><h1>HTTPS</h1><a class='btn btn-outline-light' href='{{url_for("dashboard")}}'>Dashboard</a></div>{% with messages=get_flashed_messages(with_categories=true) %}{% for c,m in messages %}<div class='alert alert-{{c}}'>{{m}}</div>{% endfor %}{% endwith %}<div class='panel'><p>Estado actual: <strong>{{"habilitado" if enabled else "deshabilitado"}}</strong></p><form method='post' action='{{url_for("tls_upload")}}' enctype='multipart/form-data'><label>Formato</label><select class='form-select mb-3' name='mode'><option value='pfx'>PFX / P12 / PKCS12</option><option value='pem'>PEM certificado + llave</option><option value='bundle'>PEM bundle</option><option value='der'>DER certificado + llave DER</option></select><label>Certificado, bundle o PFX</label><input class='form-control mb-3' type='file' name='cert' required><label>Llave privada, solo para PEM/DER separados</label><input class='form-control mb-3' type='file' name='key'><label>Password, solo para PFX/P12 si aplica</label><input class='form-control mb-3' type='password' name='password'><button class='btn btn-primary'>Activar HTTPS</button></form><form method='post' action='{{url_for("tls_disable")}}' class='mt-3'><button class='btn btn-warning'>Desactivar HTTPS</button></form></div></div></body></html>
"""

PREBETA_TEMPLATE=r"""
<!doctype html><html lang='es'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Pre-beta ReactUI - Ryuz WAN Simulator</title><link href='https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css' rel='stylesheet'><script src='https://unpkg.com/react@18/umd/react.development.js'></script><script src='https://unpkg.com/react-dom@18/umd/react-dom.development.js'></script><script src='https://unpkg.com/@babel/standalone/babel.min.js'></script><style>:root{--g:#01a982;--ink:#18212a;--cyan:#00c8ff;--purple:#614ad3;--mag:#ff5a7a;--bg:#f4faf8}body{background:radial-gradient(circle at 12% 0%,rgba(1,169,130,.22),transparent 28%),linear-gradient(135deg,#f7fffc,#eef6ff 58%,#fff7fb);color:var(--ink);min-height:100vh}.panel{background:rgba(255,255,255,.96);border:1px solid rgba(1,169,130,.25);border-top:5px solid var(--g);border-radius:8px;padding:18px;box-shadow:0 18px 42px rgba(24,33,42,.12)}.pill{display:inline-flex;gap:6px;align-items:center;border-radius:999px;padding:4px 10px;background:#e9faf5;color:#0b645c;font-weight:700}.btn-primary{background:var(--g);border-color:var(--g);color:#071512;font-weight:700}.btn-outline-dark{border-color:var(--g)}.diagram{background:#10251f;color:#dffcf3;border-radius:8px;padding:14px;white-space:pre-wrap;font-family:ui-monospace,Menlo,Consolas,monospace}.service-ok{color:#078765;font-weight:700}.service-bad{color:#b42318;font-weight:700}.table{--bs-table-bg:transparent}</style></head><body><div id='root'></div><script type='text/babel'>
const {useEffect,useState}=React;
const emptyDraft={topology:'nat',l3:{segment:'10.254',links:[{wan:'',lan:'',vlans:10,startVlan:100,baseOctet:10}]},bridge:{pairs:[{in:'',out:''},{in:'',out:''},{in:'',out:''}]},telegram:{bots:[{name:'principal',token:'',chatId:''}]}};
// Muestra el estado del host y los controles de configuración del panel integrado.
function App(){
  const [state,setState]=useState(null); const [draft,setDraft]=useState(emptyDraft); const [msg,setMsg]=useState('');
  // Carga el estado y el borrador de configuración desde el panel.
  const load=()=>fetch('/api/prebeta/state').then(r=>r.json()).then(d=>{setState(d); setDraft(Object.assign({},emptyDraft,d.draft||{}));});
  useEffect(()=>{load();},[]);
  // Envía el borrador al servidor para guardarlo.
  const save=()=>fetch('/api/prebeta/save',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(draft)}).then(r=>r.json()).then(d=>setMsg(d.message||'Guardado'));
  // Solicita el reinicio del servicio seleccionado.
  const restart=s=>fetch('/api/prebeta/daemon/restart',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({service:s})}).then(r=>r.json()).then(d=>{setMsg(d.message||d.error); setTimeout(load,1200);});
  // Prueba los datos del bot introducidos en el formulario.
  const validateBot=b=>fetch('/api/prebeta/telegram/validate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}).then(r=>r.json()).then(d=>setMsg(d.message||d.error));
  if(!state)return <div className='container py-4'>Cargando...</div>;
  const ifaces=state.interfaces||[];
  // Cambia un campo del enlace L3 seleccionado en el borrador.
  const setL3=(idx,key,val)=>{const links=[...(draft.l3?.links||[])]; links[idx]={...links[idx],[key]:val}; setDraft({...draft,l3:{...draft.l3,links}})};
  // Cambia un puerto del par de puente seleccionado en el borrador.
  const setBridge=(idx,key,val)=>{const pairs=[...(draft.bridge?.pairs||[])]; pairs[idx]={...pairs[idx],[key]:val}; setDraft({...draft,bridge:{...draft.bridge,pairs}})};
  // Añade un enlace L3 con valores iniciales al formulario.
  const addL3=()=>setDraft({...draft,l3:{...draft.l3,links:[...(draft.l3?.links||[]),{wan:'',lan:'',vlans:10,startVlan:200,baseOctet:20}].slice(0,2)}});
  const diagram=draft.topology==='bridge' ? (draft.bridge?.pairs||[]).filter(p=>p.in||p.out).map((p,i)=>`L2L #${i+1}: ${p.in||'entrada'} <== bridge ==> ${p.out||'salida'}`).join('\\n') : (draft.l3?.links||[]).map((l,i)=>`WAN ${i+1}: ${l.wan||'wan'}\\n  | NAT/DHCP VLAN ${l.startVlan||100}-${Number(l.startVlan||100)+Number(l.vlans||1)-1}\\nLAN ${i+1}: ${l.lan||'lan'} -> ${draft.l3?.segment||'10.254'}.${l.baseOctet||10}.0/24`).join('\\n\\n');
  return <div className='container-fluid py-4 px-4'><div className='d-flex justify-content-between align-items-center mb-3 flex-wrap gap-2'><div><h1>Pre-beta ReactUI</h1><span className='pill'>Version 2 draft</span> <span className='pill'>V1 estable sincronizada</span></div><a className='btn btn-outline-dark' href='/'>Volver a V1</a></div>{msg&&<div className='alert alert-info'>{msg}</div>}<div className='row g-3'><div className='col-xl-4'><div className='panel mb-3'><h4>Topologia</h4><select className='form-select mb-3' value={draft.topology} onChange={e=>setDraft({...draft,topology:e.target.value})}><option value='nat'>L3 / NAT</option><option value='bridge'>Bridge L2L</option></select>{draft.topology==='nat'&&<div><label>Segmento recomendado</label><select className='form-select mb-3' value={draft.l3?.segment||'10.254'} onChange={e=>setDraft({...draft,l3:{...draft.l3,segment:e.target.value}})}><option>10.254</option><option>172.16</option><option>192.168</option></select>{(draft.l3?.links||[]).map((l,i)=><div className='border rounded p-2 mb-2' key={i}><strong>WAN/LAN #{i+1}</strong><select className='form-select my-1' value={l.wan||''} onChange={e=>setL3(i,'wan',e.target.value)}><option value=''>WAN</option>{ifaces.map(x=><option key={x.name}>{x.name}</option>)}</select><select className='form-select my-1' value={l.lan||''} onChange={e=>setL3(i,'lan',e.target.value)}><option value=''>LAN trunk</option>{ifaces.map(x=><option key={x.name}>{x.name}</option>)}</select><div className='row g-2'><div className='col'><input className='form-control' type='number' value={l.vlans||1} onChange={e=>setL3(i,'vlans',e.target.value)} placeholder='VLANs'/></div><div className='col'><input className='form-control' type='number' value={l.startVlan||100} onChange={e=>setL3(i,'startVlan',e.target.value)} placeholder='VLAN inicial'/></div><div className='col'><input className='form-control' type='number' value={l.baseOctet||10} onChange={e=>setL3(i,'baseOctet',e.target.value)} placeholder='Octeto'/></div></div></div>)}<button className='btn btn-sm btn-outline-dark' onClick={addL3}>Agregar WAN/LAN</button></div>}{draft.topology==='bridge'&&<div>{(draft.bridge?.pairs||[]).map((p,i)=><div className='border rounded p-2 mb-2' key={i}><strong>L2L #{i+1}</strong><select className='form-select my-1' value={p.in||''} onChange={e=>setBridge(i,'in',e.target.value)}><option value=''>Entrada</option>{ifaces.map(x=><option key={x.name}>{x.name}</option>)}</select><select className='form-select my-1' value={p.out||''} onChange={e=>setBridge(i,'out',e.target.value)}><option value=''>Salida</option>{ifaces.map(x=><option key={x.name}>{x.name}</option>)}</select></div>)}</div>}<button className='btn btn-primary mt-2' onClick={save}>Guardar draft</button></div><div className='panel'><h4>Telegram multi-bot</h4>{(draft.telegram?.bots||[]).map((b,i)=><div className='border rounded p-2 mb-2' key={i}><input className='form-control my-1' value={b.name||''} onChange={e=>{const bots=[...(draft.telegram?.bots||[])]; bots[i]={...bots[i],name:e.target.value}; setDraft({...draft,telegram:{bots}})}} placeholder='Nombre'/><input className='form-control my-1' value={b.token||''} onChange={e=>{const bots=[...(draft.telegram?.bots||[])]; bots[i]={...bots[i],token:e.target.value}; setDraft({...draft,telegram:{bots}})}} placeholder='Bot token'/><input className='form-control my-1' value={b.chatId||''} onChange={e=>{const bots=[...(draft.telegram?.bots||[])]; bots[i]={...bots[i],chatId:e.target.value}; setDraft({...draft,telegram:{bots}})}} placeholder='Chat ID'/><button className='btn btn-sm btn-outline-dark' onClick={()=>validateBot(b)}>Validar sincronizacion</button></div>)}<button className='btn btn-sm btn-outline-dark' onClick={()=>setDraft({...draft,telegram:{bots:[...(draft.telegram?.bots||[]),{name:'bot',token:'',chatId:''}]}})}>Agregar bot</button></div></div><div className='col-xl-4'><div className='panel mb-3'><h4>Resumen conceptual</h4><div className='diagram'>{diagram||'Define interfaces para generar el diagrama.'}</div></div><div className='panel'><h4>Interfaces detectadas</h4><div className='table-responsive'><table className='table table-sm'><thead><tr><th>Interfaz</th><th>IP</th><th>MAC</th><th>Estado</th></tr></thead><tbody>{ifaces.map(x=><tr key={x.name}><td>{x.name}</td><td>{x.ip||'-'}</td><td>{x.mac||'-'}</td><td>{x.state}</td></tr>)}</tbody></table></div></div></div><div className='col-xl-4'><div className='panel mb-3'><h4>Daemons</h4>{(state.daemons||[]).map(s=><div className='d-flex justify-content-between align-items-center border-bottom py-2' key={s.name}><div><strong>{s.name}</strong><br/><span className={s.active==='active'?'service-ok':'service-bad'}>{s.active||'unknown'}</span> / {s.enabled||'unknown'}</div><button className='btn btn-sm btn-outline-dark' onClick={()=>restart(s.name)}>Restart</button></div>)}</div><div className='panel'><h4>DHCP leases</h4><div className='table-responsive'><table className='table table-sm'><thead><tr><th>IP</th><th>Host</th><th>MAC</th><th>Estado</th></tr></thead><tbody>{(state.leases||[]).map((l,i)=><tr key={i}><td>{l.ip}</td><td>{l.host||'-'}</td><td>{l.mac||'-'}</td><td>{l.state||'-'}</td></tr>)}</tbody></table></div></div></div></div></div>
}
ReactDOM.createRoot(document.getElementById('root')).render(<App/>);
</script></body></html>
"""

REACTUI_STAGE_TEMPLATE=r"""
<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>ReactUI pre-beta - Ryuz WAN Simulator</title>
  <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
  <script src="https://unpkg.com/react@18/umd/react.development.js"></script>
  <script src="https://unpkg.com/react-dom@18/umd/react-dom.development.js"></script>
  <script src="https://unpkg.com/@babel/standalone/babel.min.js"></script>
  <style>
    :root{--g:#01a982;--ink:#18212a;--cyan:#00c8ff;--purple:#614ad3;--pink:#ff5a7a}
    body{background:radial-gradient(circle at 12% 0%,rgba(1,169,130,.24),transparent 28%),linear-gradient(135deg,#f7fffc,#edf7ff 60%,#fff7fb);color:var(--ink);min-height:100vh}
    .panel{background:rgba(255,255,255,.96);border:1px solid rgba(1,169,130,.24);border-top:5px solid var(--g);border-radius:8px;padding:18px;box-shadow:0 18px 42px rgba(24,33,42,.12)}
    .btn-primary{background:var(--g);border-color:var(--g);color:#071512;font-weight:700}.btn-outline-dark{border-color:var(--g)}
    .pill{display:inline-flex;border-radius:999px;padding:4px 10px;background:#e9faf5;color:#0b645c;font-weight:700}
    .diagram,.plan{background:#10251f;color:#dffcf3;border-radius:8px;padding:14px;white-space:pre-wrap;font-family:ui-monospace,Menlo,Consolas,monospace}
    .ok{color:#078765;font-weight:700}.bad{color:#b42318;font-weight:700}.warn{color:#a15c00;font-weight:700}
    .table{--bs-table-bg:transparent}
  </style>
</head>
<body><div id="root"></div>
<script type="text/babel">
const {useEffect,useState}=React;
const emptyDraft={topology:'nat',l3:{segment:'10.254',links:[{wan:'',lan:'',lanMode:'vlan',vlans:10,startVlan:100,baseOctet:10,wanMode:'dhcp',wanIp:'',wanMask:'24',wanGateway:''}]},bridge:{pairs:[{in:'',out:''},{in:'',out:''},{in:'',out:''}]},telegram:{bots:[{name:'principal',token:'',chatId:''}]}};
// Muestra el estado del host y los controles de configuración del panel integrado.
function App(){
  const [state,setState]=useState(null),[draft,setDraft]=useState(emptyDraft),[result,setResult]=useState(null),[linuxPassword,setLinuxPassword]=useState(''),[live,setLive]=useState({iface:'',delay:0,jitter:0,loss:0});
  // Carga el estado y el borrador de configuración desde el panel.
  const load=()=>fetch('/api/prebeta/state').then(r=>r.json()).then(d=>{setState(d); setDraft({...emptyDraft,...(d.draft||{})});});
  useEffect(()=>{load();},[]);
  // Envía datos JSON a una operación del panel y decodifica la respuesta.
  const api=(url,body)=>fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(r=>r.json()).then(setResult);
  // Envía la topología editada al servidor para su aplicación.
  const submit=()=>fetch('/api/reactui/submit',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(draft)}).then(r=>r.json()).then(d=>{setResult(d); load();});
  // Aplica o restablece la emulación en la interfaz seleccionada.
  const applyLive=(reset=false)=>{const iface=live.iface||((state.controlInterfaces||[])[0]||''); const body=reset?{iface,delay:0,jitter:0,loss:0}:{...live,iface}; fetch('/api/reactui/netem',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(r=>r.json()).then(d=>{setResult(d); if(reset)setLive({...live,iface,delay:0,jitter:0,loss:0}); load();});};
  // Solicita mostrar los datos de Telegram tras verificar la contraseña.
  const revealTelegram=()=>fetch('/api/prebeta/telegram/reveal',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:linuxPassword})}).then(r=>r.json()).then(d=>{setResult(d); if(d.ok){setDraft({...draft,telegram:{bots:d.bots||[]}}); setLinuxPassword('');}});
  // Cambia un campo del enlace L3 seleccionado en el borrador.
  const setL3=(i,k,v)=>{const links=[...(draft.l3?.links||[])]; links[i]={...links[i],[k]:v}; setDraft({...draft,l3:{...draft.l3,links}})};
  // Cambia un puerto del par de puente seleccionado en el borrador.
  const setBridge=(i,k,v)=>{const pairs=[...(draft.bridge?.pairs||[])]; pairs[i]={...pairs[i],[k]:v}; setDraft({...draft,bridge:{...draft.bridge,pairs}})};
  // Añade un enlace L3 con valores iniciales al formulario.
  const addL3=()=>setDraft({...draft,l3:{...draft.l3,links:[...(draft.l3?.links||[]),{wan:'',lan:'',lanMode:'vlan',vlans:10,startVlan:200,baseOctet:20,wanMode:'dhcp',wanIp:'',wanMask:'24',wanGateway:''}].slice(0,2)}});
  if(!state)return <div className="container py-4">Cargando...</div>;
  const ifaces=state.interfaces||[];
  const diagram=draft.topology==='bridge'
    ? (draft.bridge?.pairs||[]).filter(p=>p.in||p.out).map((p,i)=>`L2L #${i+1}: ${p.in||'entrada'} <== bridge ==> ${p.out||'salida'}`).join('\n')
    : (draft.l3?.links||[]).map((l,i)=>`WAN ${i+1}: ${l.wan||'wan'} (${l.wanMode||'dhcp'}${l.wanMode==='manual'?`, ${l.wanIp}/${l.wanMask} gw ${l.wanGateway}`:''})\n  | NAT/DHCP ${l.lanMode==='access'?'Acceso sin etiqueta':`VLAN ${l.startVlan||100}-${Number(l.startVlan||100)+Number(l.vlans||1)-1}`}\nLAN ${i+1}: ${l.lan||'lan'} -> ${draft.l3?.segment||'10.254'}.${l.baseOctet||10}.0/24`).join('\n\n');
  return <div className="container-fluid py-4 px-4">
    <div className="d-flex justify-content-between align-items-center mb-3 flex-wrap gap-2"><div><h1>ReactUI 2.0 pre-beta</h1><span className="pill">Build ReactUI: __WANSIM_VERSION__</span> <span className="pill">V1 estable: v1.119-stable</span></div><a className="btn btn-outline-dark" href="/">Volver a Stable</a></div>
    {result&&<div className={'alert '+(result.ok?'alert-success':'alert-warning')}>{result.message||result.error||'Resultado recibido'}</div>}
    <div className="row g-3">
      <div className="col-xl-4"><div className="panel mb-3"><h4>Topologia editable</h4><select className="form-select mb-3" value={draft.topology} onChange={e=>setDraft({...draft,topology:e.target.value})}><option value="nat">L3 / NAT</option><option value="bridge">Bridge L2L</option></select>
        {draft.topology==='nat'&&<div><label className="form-label">Segmento base para redes LAN</label><select className="form-select mb-3" value={draft.l3?.segment||'10.254'} onChange={e=>setDraft({...draft,l3:{...draft.l3,segment:e.target.value}})}><option value="10.254">10.254.X.0/24 recomendado para laboratorio aislado</option><option value="172.16">172.16.X.0/24 recomendado para redes privadas medianas</option><option value="192.168">192.168.X.0/24 recomendado para pruebas pequenas</option></select>{(draft.l3?.links||[]).map((l,i)=><div className="border rounded p-3 mb-3" key={i}><strong>WAN/LAN #{i+1}</strong><label className="form-label mt-2 mb-1">Interfaz WAN - salida a Internet</label><select className="form-select" value={l.wan||''} onChange={e=>setL3(i,'wan',e.target.value)}><option value="">Selecciona WAN</option>{ifaces.map(x=><option key={x.name}>{x.name}</option>)}</select><label className="form-label mt-2 mb-1">Interfaz LAN</label><select className="form-select" value={l.lan||''} onChange={e=>setL3(i,'lan',e.target.value)}><option value="">Selecciona LAN</option>{ifaces.map(x=><option key={x.name}>{x.name}</option>)}</select><label className="form-label mt-2 mb-1" htmlFor={`lan-mode-${i}`}>Modo del puerto LAN</label><select id={`lan-mode-${i}`} className="form-select" value={l.lanMode||'vlan'} onChange={e=>setL3(i,'lanMode',e.target.value)}><option value="vlan">VLAN etiquetada (trunk)</option><option value="access">Acceso sin etiqueta (sin VLAN)</option></select><label className="form-label mt-2 mb-1">Direccionamiento de la WAN</label><select className="form-select" value={l.wanMode||'dhcp'} onChange={e=>setL3(i,'wanMode',e.target.value)}><option value="dhcp">DHCP - tomar IP, mascara y gateway automaticamente</option><option value="manual">Manual - definir IP, mascara y gateway</option></select>{l.wanMode==='manual'&&<div className="row g-2 mt-1 mb-2"><div className="col-md-4"><label className="form-label mb-1">IP WAN</label><input className="form-control" value={l.wanIp||''} onChange={e=>setL3(i,'wanIp',e.target.value)} placeholder="192.168.1.204"/></div><div className="col-md-4"><label className="form-label mb-1">Mascara/CIDR</label><input className="form-control" value={l.wanMask||'24'} onChange={e=>setL3(i,'wanMask',e.target.value)} placeholder="24 o 255.255.255.0"/></div><div className="col-md-4"><label className="form-label mb-1">Gateway WAN</label><input className="form-control" value={l.wanGateway||''} onChange={e=>setL3(i,'wanGateway',e.target.value)} placeholder="192.168.1.254"/></div></div>}<div className="row g-2 mt-1">{l.lanMode!=='access'&&<><div className="col-md-4"><label className="form-label mb-1">Numero de VLANs</label><input className="form-control" type="number" min="1" value={l.vlans||1} onChange={e=>setL3(i,'vlans',e.target.value)} placeholder="2"/></div><div className="col-md-4"><label className="form-label mb-1">ID VLAN inicial</label><input className="form-control" type="number" min="1" max="4094" value={l.startVlan||100} onChange={e=>setL3(i,'startVlan',e.target.value)} placeholder="100"/></div></>}<div className={l.lanMode==='access'?'col-12':'col-md-4'}><label className="form-label mb-1">{l.lanMode==='access'?'Tercer octeto de la subred LAN':'Tercer octeto inicial'}</label><input className="form-control" type="number" min="1" max="254" value={l.baseOctet||10} onChange={e=>setL3(i,'baseOctet',e.target.value)} placeholder="10"/></div></div></div>)}<button className="btn btn-sm btn-outline-dark" onClick={addL3}>Agregar WAN/LAN</button></div>}
        {draft.topology==='bridge'&&<div>{(draft.bridge?.pairs||[]).map((p,i)=><div className="border rounded p-2 mb-2" key={i}><strong>L2L #{i+1}</strong><select className="form-select my-1" value={p.in||''} onChange={e=>setBridge(i,'in',e.target.value)}><option value="">Entrada</option>{ifaces.map(x=><option key={x.name}>{x.name}</option>)}</select><select className="form-select my-1" value={p.out||''} onChange={e=>setBridge(i,'out',e.target.value)}><option value="">Salida</option>{ifaces.map(x=><option key={x.name}>{x.name}</option>)}</select></div>)}</div>}
        <div className="d-flex flex-wrap gap-2 mt-3"><button className="btn btn-primary" onClick={submit}>Enviar parametros</button><button className="btn btn-outline-dark" onClick={()=>api('/api/prebeta/save',draft)}>Guardar draft</button><button className="btn btn-outline-dark" onClick={()=>api('/api/reactui/validate',draft)}>Validar</button><button className="btn btn-outline-dark" onClick={()=>api('/api/reactui/plan',draft)}>Plan de despliegue</button></div></div>
        <div className="panel"><h4>Telegram multi-bot</h4><div className="input-group mb-2"><input className="form-control" type="password" value={linuxPassword} onChange={e=>setLinuxPassword(e.target.value)} placeholder="Password Linux para revelar token/chat id"/><button className="btn btn-outline-dark" onClick={revealTelegram}>Revelar</button></div>{(draft.telegram?.bots||[]).map((b,i)=><div className="border rounded p-2 mb-2" key={i}><label className="form-label mb-1">Nombre del bot</label><input className="form-control mb-2" value={b.name||''} onChange={e=>{const bots=[...(draft.telegram?.bots||[])]; bots[i]={...bots[i],name:e.target.value}; setDraft({...draft,telegram:{bots}})}} placeholder="principal"/><label className="form-label mb-1">Bot token</label><input className="form-control mb-2" value={b.token||''} onChange={e=>{const bots=[...(draft.telegram?.bots||[])]; bots[i]={...bots[i],token:e.target.value}; setDraft({...draft,telegram:{bots}})}} placeholder="__hidden__ hasta revelar"/><label className="form-label mb-1">Chat ID</label><input className="form-control mb-2" value={b.chatId||''} onChange={e=>{const bots=[...(draft.telegram?.bots||[])]; bots[i]={...bots[i],chatId:e.target.value}; setDraft({...draft,telegram:{bots}})}} placeholder="__hidden__ hasta revelar"/><button className="btn btn-sm btn-outline-dark" onClick={()=>api('/api/prebeta/telegram/validate',{...b,index:i})}>Validar sincronizacion</button></div>)}<button className="btn btn-sm btn-outline-dark" onClick={()=>setDraft({...draft,telegram:{bots:[...(draft.telegram?.bots||[]),{name:'bot',token:'',chatId:''}]}})}>Agregar bot</button></div></div>
      <div className="col-xl-4"><div className="panel mb-3"><h4>Diagrama conceptual</h4><div className="diagram">{diagram||'Define interfaces para generar el diagrama.'}</div></div><div className="panel"><h4>Resultado validacion/plan</h4><pre className="plan">{result?JSON.stringify(result,null,2):'Sin validacion todavia.'}</pre></div></div>
      <div className="col-xl-4"><div className="panel mb-3"><h4>Inyeccion en vivo</h4><label className="form-label">Interfaz activa</label><select className="form-select mb-2" value={live.iface||((state.controlInterfaces||[])[0]||'')} onChange={e=>setLive({...live,iface:e.target.value})}>{(state.controlInterfaces||[]).map(i=><option key={i} value={i}>{state.meta?.[i]?.label||i}</option>)}</select><div className="row g-2"><div className="col"><label className="form-label mb-1">Delay ms</label><input className="form-control" type="number" min="0" value={live.delay} onChange={e=>setLive({...live,delay:e.target.value})}/></div><div className="col"><label className="form-label mb-1">Jitter ms</label><input className="form-control" type="number" min="0" value={live.jitter} onChange={e=>setLive({...live,jitter:e.target.value})}/></div><div className="col"><label className="form-label mb-1">Perdida %</label><input className="form-control" type="number" min="0" max="100" value={live.loss} onChange={e=>setLive({...live,loss:e.target.value})}/></div></div><div className="d-flex gap-2 mt-3"><button className="btn btn-primary" onClick={()=>applyLive(false)}>Aplicar ahora</button><button className="btn btn-outline-dark" onClick={()=>applyLive(true)}>Reset</button></div></div><div className="panel mb-3"><h4>Daemons</h4>{(state.daemons||[]).map(s=><div className="d-flex justify-content-between align-items-center border-bottom py-2" key={s.name}><div><strong>{s.name}</strong><br/><span className={s.active==='active'?'ok':'bad'}>{s.active||'unknown'}</span> / {s.enabled||'unknown'}</div><button className="btn btn-sm btn-outline-dark" onClick={()=>api('/api/prebeta/daemon/restart',{service:s.name})}>Restart</button></div>)}</div><div className="panel"><h4>DHCP leases</h4><table className="table table-sm"><thead><tr><th>IP</th><th>Host</th><th>MAC</th><th>Estado</th></tr></thead><tbody>{(state.leases||[]).map((l,i)=><tr key={i}><td>{l.ip}</td><td>{l.host||'-'}</td><td>{l.mac||'-'}</td><td>{l.state||'-'}</td></tr>)}</tbody></table></div></div>
    </div></div>
}
ReactDOM.createRoot(document.getElementById('root')).render(<App/>);
</script></body></html>
"""

# Difiere el reinicio del servicio para que pueda terminar la respuesta HTTP.
def restart_service_later():
    # Espera y solicita el reinicio del servicio del panel.
    def _restart():
        try:
            subprocess.run('sudo systemctl restart wansim.service',shell=True,timeout=20)
        except Exception as e:
            logger.error(f'No se pudo reiniciar wansim.service: {e}')
    threading.Timer(1.0,_restart).start()

# Guarda si HTTPS debe estar habilitado en la configuración del panel.
def write_tls_config(enabled):
    try:
        lines=[]
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE,'r',encoding='utf-8',errors='ignore') as f:
                lines=f.read().splitlines()
        values={'ENABLE_HTTPS':'s' if enabled else 'n','TLS_MODE':'web','TLS_CERT_FILE':TLS_CERT_FILE,'TLS_KEY_FILE':TLS_KEY_FILE,'TLS_ENABLE_FILE':TLS_ENABLE_FILE}
        seen=set(); out=[]
        for line in lines:
            key=line.split('=',1)[0] if '=' in line else ''
            if key in values:
                out.append(f'{key}={values[key]}'); seen.add(key)
            else:
                out.append(line)
        for key,val in values.items():
            if key not in seen: out.append(f'{key}={val}')
        with open(CONFIG_FILE,'w',encoding='utf-8') as f:
            f.write('\n'.join(out)+'\n')
    except Exception as e:
        logger.error(f'No se pudo actualizar config TLS: {e}')

# Copia el archivo subido desde el campo indicado al destino local.
def save_upload(field, target):
    item=request.files.get(field)
    if not item or not item.filename:
        raise ValueError(f'Archivo requerido: {field}')
    item.save(target)

# Comprueba que el material TLS instalado pueda utilizarse como par.
def validate_tls_pair():
    import ssl
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(TLS_CERT_FILE,TLS_KEY_FILE)

# Convierte e instala el certificado y la clave enviados en el formulario.
def install_tls_from_request():
    os.makedirs(TLS_DIR,exist_ok=True)
    os.chmod(TLS_DIR,0o700)
    mode=(request.form.get('mode') or '').strip()
    cert_tmp=os.path.join(TLS_DIR,'upload_cert.tmp')
    key_tmp=os.path.join(TLS_DIR,'upload_key.tmp')
    save_upload('cert',cert_tmp)
    password=request.form.get('password') or ''
    if mode=='pfx':
        c=subprocess.run(['openssl','pkcs12','-in',cert_tmp,'-clcerts','-nokeys','-out',TLS_CERT_FILE,'-passin',f'pass:{password}'],capture_output=True,text=True,timeout=30)
        k=subprocess.run(['openssl','pkcs12','-in',cert_tmp,'-nocerts','-nodes','-out',TLS_KEY_FILE,'-passin',f'pass:{password}'],capture_output=True,text=True,timeout=30)
        if c.returncode or k.returncode: raise ValueError((c.stderr or '')+(k.stderr or ''))
    elif mode=='pem':
        save_upload('key',key_tmp)
        os.replace(cert_tmp,TLS_CERT_FILE); os.replace(key_tmp,TLS_KEY_FILE)
    elif mode=='bundle':
        os.replace(cert_tmp,TLS_CERT_FILE)
        with open(TLS_CERT_FILE,'rb') as src, open(TLS_KEY_FILE,'wb') as dst: dst.write(src.read())
    elif mode=='der':
        save_upload('key',key_tmp)
        c=subprocess.run(['openssl','x509','-inform','DER','-in',cert_tmp,'-out',TLS_CERT_FILE],capture_output=True,text=True,timeout=30)
        k=subprocess.run(['openssl','rsa','-inform','DER','-in',key_tmp,'-out',TLS_KEY_FILE],capture_output=True,text=True,timeout=30)
        if c.returncode or k.returncode: raise ValueError((c.stderr or '')+(k.stderr or ''))
    else:
        raise ValueError('Formato TLS no soportado')
    os.chmod(TLS_CERT_FILE,0o600); os.chmod(TLS_KEY_FILE,0o600)
    validate_tls_pair()
    with open(TLS_ENABLE_FILE,'w',encoding='utf-8') as f: f.write('enabled\n')
    write_tls_config(True)

@app.route('/tls')
# Consulta la configuración y el estado de HTTPS.
def tls_settings():
    return render_template_string(TLS_TEMPLATE, enabled=tls_is_ready())

@app.route('/tls/upload',methods=['POST'])
# Procesa la carga de material TLS y prepara la activación de HTTPS.
def tls_upload():
    try:
        install_tls_from_request()
        flash('Certificado instalado. El servicio se reiniciara en HTTPS. Vuelve a abrir el dashboard con https://','success')
        restart_service_later()
    except Exception as e:
        logger.exception('Error configurando TLS')
        flash(f'No se pudo activar HTTPS: {e}','danger')
    return redirect(url_for('tls_settings'))

@app.route('/tls/disable',methods=['POST'])
# Desactiva HTTPS en la configuración del panel.
def tls_disable():
    try:
        if TLS_ENABLE_FILE and os.path.exists(TLS_ENABLE_FILE): os.remove(TLS_ENABLE_FILE)
        write_tls_config(False)
        flash('HTTPS desactivado. El servicio se reiniciara en HTTP.','success')
        restart_service_later()
    except Exception as e:
        flash(f'No se pudo desactivar HTTPS: {e}','danger')
    return redirect(url_for('tls_settings'))

# Lee los parámetros guardados en el archivo de configuración del panel.
def read_config_file():
    data={}
    try:
        with open(CONFIG_FILE,'r',encoding='utf-8',errors='ignore') as f:
            for line in f:
                line=line.strip()
                if not line or line.startswith('#') or '=' not in line: continue
                try:
                    parsed=shlex.split(line,comments=False,posix=True)
                    if parsed and '=' in parsed[0]:
                        k,v=parsed[0].split('=',1); data[k]=v
                        continue
                except Exception:
                    pass
                k,v=line.split('=',1); data[k]=v.strip('"').strip("'")
    except Exception:
        pass
    return data

# Enumera las interfaces disponibles y su estado.
def list_interfaces():
    items=[]
    root='/sys/class/net'
    try:
        names=sorted(n for n in os.listdir(root) if n!='lo')
    except Exception:
        names=[]
    ip_map={}
    ok,out=run("ip -o -4 addr show")
    if ok:
        for line in out.splitlines():
            parts=line.split()
            if len(parts)>=4: ip_map[parts[1]]=parts[3].split('/')[0]
    for name in names:
        try:
            mac=open(os.path.join(root,name,'address'),encoding='utf-8').read().strip()
        except Exception:
            mac=''
        try:
            state=open(os.path.join(root,name,'operstate'),encoding='utf-8').read().strip()
        except Exception:
            state='unknown'
        items.append({'name':name,'mac':mac,'state':state,'ip':ip_map.get(name,'')})
    return items

# Consulta el estado del servicio indicado en systemd.
def service_state(name):
    safe={'wansim.service','wansim-l2-persist.service','isc-dhcp-server','dhcpd','iptables'}
    if name not in safe:
        return {'name':name,'active':'blocked','enabled':'blocked'}
    ok_a,out_a=run(f'systemctl is-active {name} 2>/dev/null || true')
    ok_e,out_e=run(f'systemctl is-enabled {name} 2>/dev/null || true')
    return {'name':name,'active':out_a.strip() or 'unknown','enabled':out_e.strip() or 'unknown'}

# Reúne los estados de los servicios supervisados por el panel.
def daemon_list():
    names=['wansim.service']
    if DHCP_SERVICE: names.append(DHCP_SERVICE)
    names.extend(['wansim-l2-persist.service','iptables'])
    dedup=[]
    for n in names:
        if n and n not in dedup: dedup.append(n)
    return [service_state(n) for n in dedup]

# Lee las concesiones DHCP para mostrar direcciones y clientes.
def read_dhcp_leases():
    paths=['/var/lib/dhcp/dhcpd.leases','/var/lib/dhcpd/dhcpd.leases','/var/lib/dhcp/dhcpd.leases~']
    text=''
    for p in paths:
        try:
            with open(p,'r',encoding='utf-8',errors='ignore') as f:
                text=f.read()
                break
        except Exception:
            continue
    leases=[]
    for m in re.finditer(r'lease\s+([0-9.]+)\s+\{(.*?)\}',text,re.S):
        body=m.group(2); ip=m.group(1)
        mac=re.search(r'hardware\s+ethernet\s+([^;]+);',body)
        host=re.search(r'client-hostname\s+"([^"]+)"',body)
        state=re.search(r'binding\s+state\s+([^;]+);',body)
        leases.append({'ip':ip,'mac':mac.group(1) if mac else '', 'host':host.group(1) if host else '', 'state':state.group(1) if state else ''})
    return leases[-80:]

# Construye el borrador que usa el editor al comenzar.
def default_prebeta_draft():
    cfg=read_config_file()
    draft={'topology':'bridge' if cfg.get('TOPOLOGY_MODE')=='bridge' else 'nat','l3':{'segment':cfg.get('SEGMENT_PREFIX','10.254'),'links':[]},'bridge':{'pairs':[]},'telegram':{'bots':[{'name':'principal','token':TELEGRAM_TOKEN,'chatId':TELEGRAM_CHAT_ID}]}}
    for link in (cfg.get('L3_LINKS_CSV') or '').split(';'):
        parts=link.split(':')
        if len(parts)>=6:
            _,wan,lan,start,octet,segment=parts[:6]
            mode=parts[6] if len(parts)>6 and parts[6] else 'dhcp'
            cidr=parts[7] if len(parts)>7 else ''
            gateway=parts[8] if len(parts)>8 else ''
            lan_mode=parts[9] if len(parts)>9 and parts[9] else 'vlan'
            count=parts[10] if len(parts)>10 and parts[10] else cfg.get('NUM_VLANS','10')
            wan_ip,wan_mask='','24'
            if cidr and '/' in cidr:
                wan_ip,wan_mask=cidr.split('/',1)
            draft['l3']['segment']=segment
            draft['l3']['links'].append({'wan':wan,'lan':lan,'lanMode':lan_mode,'vlans':1 if lan_mode=='access' else count,'startVlan':start,'baseOctet':octet,'wanMode':mode,'wanIp':wan_ip,'wanMask':wan_mask,'wanGateway':gateway})
    if not draft['l3']['links']:
        draft['l3']['links']=[{'wan':cfg.get('WAN_IF',''),'lan':cfg.get('LAN_IF',''),'vlans':cfg.get('NUM_VLANS','10'),'startVlan':cfg.get('START_VLAN','100'),'baseOctet':cfg.get('BASE_OCTET','10'),'wanMode':'dhcp','wanIp':'','wanMask':'24','wanGateway':''}]
    for pair in (cfg.get('BRIDGE_PAIRS_CSV') or '').split(';'):
        parts=pair.split(':')
        if len(parts)>=3: draft['bridge']['pairs'].append({'in':parts[1],'out':parts[2]})
    while len(draft['bridge']['pairs'])<3:
        draft['bridge']['pairs'].append({'in':'','out':''})
    return draft

# Recupera el borrador guardado o los valores iniciales del editor.
def load_prebeta_draft():
    try:
        with open(PREBETA_STATE_FILE,'r',encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default_prebeta_draft()

# Oculta las credenciales del borrador antes de devolverlo a la interfaz.
def sanitize_prebeta_draft(draft):
    safe=json.loads(json.dumps(draft))
    bots=((safe.get('telegram') or {}).get('bots') or [])
    for bot in bots:
        if bot.get('token'): bot['token']='__hidden__'
        if bot.get('chatId'): bot['chatId']='__hidden__'
    return safe

# Recupera las credenciales existentes cuando el formulario conserva el marcador oculto.
def merge_hidden_telegram_secrets(incoming, existing):
    bots=(incoming.get('telegram') or {}).get('bots') or []
    old=(existing.get('telegram') or {}).get('bots') or []
    for i,bot in enumerate(bots):
        old_bot=old[i] if i < len(old) else {}
        if bot.get('token') == '__hidden__': bot['token']=old_bot.get('token','')
        if bot.get('chatId') == '__hidden__': bot['chatId']=old_bot.get('chatId','')
    incoming['telegram']={'bots':bots}
    return incoming

# Comprueba la contraseña del sistema antes de mostrar datos protegidos.
def verify_linux_password(password):
    if not password:
        return False
    checks=[
        ['sudo','-k','-S','-p','','true'],
        ['su',CURRENT_USER_NAME,'-c','true']
    ]
    for cmd in checks:
        try:
            proc=subprocess.run(cmd,input=password+'\n',text=True,capture_output=True,timeout=12)
            if proc.returncode==0:
                return True
        except Exception as e:
            logger.error(f'Verificacion de password fallo con {cmd}: {e}')
    return False

@app.route('/prebeta')
# Sirve la interfaz del editor de topología.
def prebeta():
    return render_template_string(REACTUI_STAGE_TEMPLATE)

@app.route('/api/prebeta/state')
# Devuelve el borrador y el estado del host que necesita el editor.
def prebeta_state():
    return jsonify({'version':'pre-beta-reactui','topology':TOPOLOGY_MODE,'interfaces':list_interfaces(),'controlInterfaces':CONTROL_INTERFACES,'meta':INTERFACE_META,'draft':sanitize_prebeta_draft(load_prebeta_draft()),'daemons':daemon_list(),'leases':read_dhcp_leases()})

@app.route('/api/prebeta/save',methods=['POST'])
# Guarda el borrador recibido desde el editor.
def prebeta_save():
    try:
        data=request.get_json(force=True,silent=False)
        data=merge_hidden_telegram_secrets(data, load_prebeta_draft())
        write_prebeta_draft(data)
        return jsonify({'ok':True,'message':'Draft pre-beta guardado y disponible para la siguiente evolucion.'})
    except Exception as e:
        logger.exception('No se pudo guardar prebeta')
        return jsonify({'ok':False,'error':str(e)}),400

# Interpreta los parámetros LAN según el modo de acceso o VLAN.
def l3_lan_settings(link):
    mode=link.get('lanMode') or 'vlan'
    if mode not in ('vlan','access'):
        raise ValueError('Modo LAN debe ser vlan o access.')
    count=1 if mode=='access' else int(link.get('vlans') or 0)
    start=0 if mode=='access' else int(link.get('startVlan') or 0)
    base=int(link.get('baseOctet') or 0)
    if count < 1 or base < 1 or base+count-1 > 254:
        raise ValueError('La cantidad de redes y sus octetos deben caber en 1-254.')
    if mode=='vlan' and (start < 1 or start+count-1 > 4094):
        raise ValueError('Rango VLAN fuera de 1-4094.')
    return mode,count,start,base

# Comprueba los campos y la coherencia de la topología propuesta por ReactUI.
def validate_reactui_draft(draft):
    errors=[]; warnings=[]; actions=[]
    interfaces={x['name'] for x in list_interfaces()}
    used_ifaces=set()
    if draft.get('topology')=='nat':
        l3=draft.get('l3') or {}
        segment=l3.get('segment') or '10.254'
        vlan_ranges=[]; octet_ranges=[]
        links=l3.get('links') or []
        if not 1 <= len(links) <= 2:
            errors.append('L3/NAT permite de 1 a 2 pares WAN/LAN.')
        for idx,link in enumerate(links,1):
            wan=link.get('wan') or ''
            lan=link.get('lan') or ''
            if wan not in interfaces: errors.append(f'Par #{idx}: WAN no existe o esta vacia.')
            if lan not in interfaces: errors.append(f'Par #{idx}: LAN no existe o esta vacia.')
            if wan and lan and wan==lan: errors.append(f'Par #{idx}: WAN y LAN no pueden ser la misma interfaz.')
            for iface in (wan,lan):
                if iface and iface in used_ifaces: errors.append(f'Par #{idx}: interfaz repetida: {iface}.')
                if iface: used_ifaces.add(iface)
            try:
                lan_mode,vlans,start,base=l3_lan_settings(link)
                ipaddress.IPv4Network(f'{segment}.{base}.0/24')
                vr=(start,start+vlans-1); orng=(base,base+vlans-1)
                if lan_mode=='vlan':
                    if any(vr[0] <= r[1] and vr[1] >= r[0] for r in vlan_ranges): errors.append(f'Par #{idx}: rango VLAN se solapa con otro par.')
                    vlan_ranges.append(vr)
                if any(orng[0] <= r[1] and orng[1] >= r[0] for r in octet_ranges): errors.append(f'Par #{idx}: rango de octetos se solapa con otro par.')
                octet_ranges.append(orng)
                if (link.get('wanMode') or 'dhcp') == 'manual':
                    ip=link.get('wanIp') or ''; mask=str(link.get('wanMask') or ''); gw=link.get('wanGateway') or ''
                    iface=ipaddress.ip_interface(f'{ip}/{mask.lstrip("/")}')
                    ipaddress.ip_address(gw)
                    wan_net=iface.network
                    for octet in range(base,base+vlans):
                        lan_net=ipaddress.ip_network(f'{segment}.{octet}.0/24')
                        if wan_net.overlaps(lan_net): errors.append(f'Par #{idx}: WAN {wan_net} se solapa con LAN {lan_net}.')
                    actions.append(f'Configurar {wan} manual {iface.with_prefixlen} gateway {gw}.')
                else:
                    actions.append(f'Configurar {wan} por DHCP o conservar lease vigente.')
                if lan_mode=='access':
                    actions.append(f'Configurar LAN {lan} en acceso sin etiqueta: IP {segment}.{base}.1/24, DHCP en la interfaz fisica; sin ID VLAN.')
                else:
                    actions.append(f'Crear {vlans} VLAN(s) desde ID {start} en {lan}, segmento {segment}.{base}.0/24 en adelante.')
                actions.append(f'Aplicar NAT hacia {wan} para las subredes del par #{idx}.')
            except Exception as e:
                errors.append(f'Par #{idx}: parametros IP/VLAN invalidos: {e}')
    else:
        pairs=(draft.get('bridge') or {}).get('pairs') or []
        active=[p for p in pairs if p.get('in') or p.get('out')]
        if not 1 <= len(active) <= 3: errors.append('Bridge L2L requiere de 1 a 3 pares activos.')
        for idx,pair in enumerate(active,1):
            inn=pair.get('in') or ''; out=pair.get('out') or ''
            if inn not in interfaces: errors.append(f'L2L #{idx}: entrada no existe o esta vacia.')
            if out not in interfaces: errors.append(f'L2L #{idx}: salida no existe o esta vacia.')
            if inn and out and inn==out: errors.append(f'L2L #{idx}: entrada y salida no pueden ser iguales.')
            for iface in (inn,out):
                if iface and iface in used_ifaces: errors.append(f'L2L #{idx}: interfaz repetida: {iface}.')
                if iface: used_ifaces.add(iface)
            actions.append(f'Crear bridge L2L #{idx}: {inn} <-> {out}.')
    if (draft.get('telegram') or {}).get('bots'):
        actions.append('Actualizar definicion multi-bot Telegram y validar getMe/getChat antes de activar.')
    if errors:
        warnings.append('No se debe aplicar hasta resolver los errores.')
    else:
        actions.insert(0,'Tomar snapshot de configuracion estable y preparar rollback.')
        actions.append('Reiniciar servicios y validar dashboard, DHCP, NAT/bridge y Telegram.')
    return {'ok':not errors,'errors':errors,'warnings':warnings,'actions':actions}

# Escribe el borrador del editor en su archivo persistente.
def write_prebeta_draft(draft):
    os.makedirs(os.path.dirname(PREBETA_STATE_FILE),exist_ok=True)
    with open(PREBETA_STATE_FILE,'w',encoding='utf-8') as f:
        json.dump(draft,f,ensure_ascii=False,indent=2)

# Calcula los parámetros efectivos de un enlace L3 para aplicar el borrador.
def normalize_l3_link(idx, link, segment):
    lan_mode,vlans,start,base=l3_lan_settings(link)
    mode=(link.get('wanMode') or 'dhcp').lower()
    cidr=''
    gateway=''
    if mode == 'manual':
        mask=str(link.get('wanMask') or '24').lstrip('/')
        cidr=ipaddress.ip_interface(f"{link.get('wanIp')}/{mask}").with_prefixlen
        gateway=str(ipaddress.ip_address(link.get('wanGateway') or ''))
    else:
        mode='dhcp'
    return {
        'idx':idx,'wan':link.get('wan') or '','lan':link.get('lan') or '',
        'vlans':vlans,'start':start,'base':base,'segment':segment,
        'mode':mode,'cidr':cidr,'gateway':gateway,'lan_mode':lan_mode
    }

# Consulta la dirección IPv4 asignada a la interfaz.
def runtime_iface_ip(iface):
    ok,out=run_shell(f"ip -o -4 addr show dev {q(iface)} scope global",timeout=5)
    if not ok:
        ok,out=run_shell(f"ip -o -4 addr show dev {q(iface)}",timeout=5)
    for line in out.splitlines():
        parts=line.split()
        if len(parts) >= 4 and '/' in parts[3]:
            return parts[3].split('/')[0]
    return 'N/D'

# Consulta la dirección pública de salida a través de la interfaz.
def runtime_iface_public_ip(iface):
    for endpoint in ('https://api.ipify.org','https://ifconfig.me/ip','https://icanhazip.com'):
        ok,out=run_shell(f"curl --interface {q(iface)} -fsS --max-time 5 {q(endpoint)}",timeout=8)
        value=(out or '').strip()
        if ok and re.match(r'^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$',value):
            return value
    return 'N/D'

# Sondea el ancho de banda de la interfaz seleccionada.
def runtime_iface_bw(iface):
    ok,out=run_shell(f"curl --interface {q(iface)} -LfsS --max-time 8 -o /dev/null -w '%{{speed_download}}' https://speed.cloudflare.com/__down?bytes=3000000",timeout=10)
    try:
        bps=float((out or '').strip())
        return f'{(bps*8)/1000000:.2f} Mbps'
    except Exception:
        return 'N/D'

# Retira los recursos gestionados de la topología anterior antes de aplicar la siguiente.
def cleanup_runtime_topology(actions):
    for iface in list(CONTROL_INTERFACES):
        if re.match(r'^v\d+_\d+$',iface or ''):
            action_step(actions,f'Eliminar VLAN administrada {iface}',f'sudo ip link del {q(iface)}',critical=False,timeout=10)
            remove_netem_state(iface)
        else:
            meta=INTERFACE_META.get(iface,{})
            if meta.get('role')=='L3/NAT' and meta.get('lan')==iface and meta.get('subnet'):
                network=ipaddress.IPv4Network(meta['subnet'])
                address=f'{network.network_address+1}/{network.prefixlen}'
                action_step(actions,f'Retirar IP LAN de acceso {iface}',f'sudo ip addr del {q(address)} dev {q(iface)}',critical=False,timeout=5)
            action_step(actions,f'Limpiar qdisc {iface}',f'sudo tc qdisc del dev {q(iface)} root 2>/dev/null || true',critical=False,timeout=5)
            action_step(actions,f'Sacar {iface} de bridge previo',f'sudo ip link set {q(iface)} nomaster 2>/dev/null || true',critical=False,timeout=5)
            remove_netem_state(iface)
    try:
        names=sorted(os.listdir('/sys/class/net'))
    except Exception:
        names=[]
    for name in names:
        if re.match(r'^br_wan\d+$',name or '') and os.path.isdir(f'/sys/class/net/{name}/bridge'):
            action_step(actions,f'Eliminar bridge administrado {name}',f'sudo ip link del {q(name)}',critical=False,timeout=10)

# Retira las reglas NAT directas gestionadas por la configuración anterior.
def remove_direct_nat_rules(actions):
    removed=0
    if isinstance(INTERFACE_META,dict):
        for meta in INTERFACE_META.values():
            wan=meta.get('wan','') if isinstance(meta,dict) else ''
            subnet=meta.get('subnet','') if isinstance(meta,dict) else ''
            if not wan or not subnet:
                continue
            while True:
                ok,_=run_shell(f'sudo iptables -t nat -D POSTROUTING -o {q(wan)} -s {q(subnet)} -j MASQUERADE',timeout=5)
                if not ok:
                    break
                removed+=1
    actions.append({'ok':True,'label':'Limpiar NAT directo previo','cmd':'iptables -D POSTROUTING ...','output':f'{removed} regla(s) removidas'})

# Prepara las reglas de traducción para las redes LAN y sus salidas WAN.
def configure_runtime_nat(nat_rules, actions):
    remove_direct_nat_rules(actions)
    action_step(actions,'Crear cadena NAT WAN_SIM', 'sudo iptables -t nat -N WANSIM_POSTROUTING 2>/dev/null || true', critical=False, timeout=5)
    action_step(actions,'Limpiar cadena NAT WAN_SIM', 'sudo iptables -t nat -F WANSIM_POSTROUTING', timeout=5)
    ok,_=run_shell('sudo iptables -t nat -C POSTROUTING -j WANSIM_POSTROUTING',timeout=5)
    if not ok:
        action_step(actions,'Anclar cadena NAT WAN_SIM', 'sudo iptables -t nat -A POSTROUTING -j WANSIM_POSTROUTING', timeout=5)
    for wan,subnet in nat_rules:
        action_step(actions,f'NAT {subnet} -> {wan}',f'sudo iptables -t nat -A WANSIM_POSTROUTING -o {q(wan)} -s {q(subnet)} -j MASQUERADE',timeout=5)
    action_step(actions,'Persistir reglas iptables',f'sudo iptables-save | sudo tee {q(IPTABLES_SAVE_FILE)} >/dev/null',critical=False,timeout=10)

# Genera las subredes y aplica la configuración del servidor DHCP.
def configure_runtime_dhcp(dhcp_rows, actions):
    if not dhcp_rows:
        action_step(actions,'Detener DHCP sin redes LAN',f'sudo systemctl stop {q(DHCP_SERVICE)}',critical=False,timeout=12)
        return
    conf=['default-lease-time 600;','max-lease-time 7200;','authoritative;','']
    ifaces=[]
    for segment,octet,iface in dhcp_rows:
        ifaces.append(iface)
        conf.extend([
            f'subnet {segment}.{octet}.0 netmask 255.255.255.0 {{',
            f'    range {segment}.{octet}.100 {segment}.{octet}.200;',
            f'    option routers {segment}.{octet}.1;',
            '}',
            ''
        ])
    tmp='/tmp/wansim_reactui_dhcpd.conf'
    with open(tmp,'w',encoding='utf-8') as f:
        f.write('\n'.join(conf))
    defaults=f'INTERFACESv4="{" ".join(ifaces)}"\nDHCPDARGS="{" ".join(ifaces)}"\n'
    tmp_defaults='/tmp/wansim_reactui_dhcp_defaults'
    with open(tmp_defaults,'w',encoding='utf-8') as f:
        f.write(defaults)
    action_step(actions,'Publicar dhcpd.conf',f'cat {q(tmp)} | sudo tee /etc/dhcp/dhcpd.conf >/dev/null',timeout=10)
    action_step(actions,'Publicar interfaces DHCP',f'cat {q(tmp_defaults)} | sudo tee {q(DHCP_DEFAULT_FILE)} >/dev/null',critical=False,timeout=10)
    action_step(actions,'Validar DHCP', 'sudo dhcpd -t -cf /etc/dhcp/dhcpd.conf', timeout=12)
    action_step(actions,'Reiniciar DHCP',f'sudo systemctl enable {q(DHCP_SERVICE)} >/dev/null 2>&1; sudo systemctl restart {q(DHCP_SERVICE)}',timeout=20)

# Persiste los datos efectivos de la topología que acaba de aplicarse.
def write_runtime_config(draft, runtime):
    cfg=read_config_file()
    lines=[]
    topology=draft.get('topology') or 'nat'
    lines.append(f'TOPOLOGY_MODE={topology}')
    if topology == 'nat':
        links=runtime.get('links',[])
        l3_csv=';'.join(f"{x['idx']}:{x['wan']}:{x['lan']}:{x['start']}:{x['base']}:{x['segment']}:{x['mode']}:{x['cidr']}:{x['gateway']}:{x['lan_mode']}:{x['vlans']}" for x in links)
        first=links[0] if links else {}
        lines.extend([
            f'NUM_L3_LINKS={len(links)}',
            f'L3_LINKS_CSV={l3_csv}',
            f"NUM_VLANS={first.get('vlans',0)}",
            f"START_VLAN={first.get('start',0)}",
            'CONFIG_DHCP=s',
            f"SEGMENT_PREFIX={first.get('segment',draft.get('l3',{}).get('segment','10.254'))}",
            f"BASE_OCTET={first.get('base',0)}",
            f"WAN_IF={first.get('wan','')}",
            f"LAN_IF={first.get('lan','')}",
            'DEST_IF=',
            'CONFIG_TC=s',
            'IS_MGMT=n',
            'NUM_BRIDGE_IFACES=0',
            'NUM_BRIDGE_PAIRS=0',
            'BRIDGE_INTERFACES_CSV=',
            'BRIDGE_PAIRS_CSV='
        ])
    else:
        pairs=runtime.get('pairs',[])
        csv=';'.join(f"{p['bridge']}:{p['in']}:{p['out']}" for p in pairs)
        control=','.join(runtime.get('control',[]))
        first=pairs[0] if pairs else {}
        lines.extend([
            'NUM_L3_LINKS=0','L3_LINKS_CSV=','NUM_VLANS=0','START_VLAN=0',
            'CONFIG_DHCP=n','SEGMENT_PREFIX=','BASE_OCTET=0',
            'WAN_IF=','LAN_IF=','DEST_IF=',
            'CONFIG_TC=s','IS_MGMT=n',
            f"NUM_BRIDGE_IFACES={len(runtime.get('control',[]))}",
            f"NUM_BRIDGE_PAIRS={len(pairs)}",
            f'BRIDGE_INTERFACES_CSV={control}',
            f'BRIDGE_PAIRS_CSV={csv}'
        ])
    for key,default in (
        ('INTEGRATE_TELEGRAM','n'),('TELEGRAM_TOKEN',''),('TELEGRAM_CHAT_ID',''),
        ('ENABLE_HTTPS','n'),('TLS_MODE','none'),('TLS_CERT_FILE',TLS_CERT_FILE),
        ('TLS_KEY_FILE',TLS_KEY_FILE),('TLS_ENABLE_FILE',TLS_ENABLE_FILE)
    ):
        lines.append(f'{key}={cfg.get(key,default)}')
    rendered=[]
    for line in lines:
        key,value=line.split('=',1)
        rendered.append(f'{key}={shlex.quote(str(value))}')
    with open(CONFIG_FILE,'w',encoding='utf-8') as f:
        f.write('\n'.join(rendered)+'\n')

# Construye interfaces y redes LAN y configura NAT y DHCP para los enlaces L3.
def apply_runtime_nat(draft, actions):
    segment=((draft.get('l3') or {}).get('segment') or '10.254').strip()
    links=[normalize_l3_link(i,link,segment) for i,link in enumerate((draft.get('l3') or {}).get('links') or [],1)]
    cleanup_runtime_topology(actions)
    control=[]; meta={}; nat_rules=[]; dhcp_rows=[]
    action_step(actions,'Habilitar forwarding IPv4','sudo sysctl -w net.ipv4.ip_forward=1 >/dev/null',timeout=5)
    for link in links:
        action_step(actions,f"Activar WAN {link['wan']}",f"sudo ip link set {q(link['wan'])} up",critical=False,timeout=5)
        action_step(actions,f"Activar LAN {link['lan']}",f"sudo ip link set {q(link['lan'])} up",critical=False,timeout=5)
        if link['mode'] == 'manual':
            metric=200+link['idx']
            action_step(actions,f"WAN manual {link['wan']}",f"sudo ip addr flush dev {q(link['wan'])}; sudo ip addr add {q(link['cidr'])} dev {q(link['wan'])}; sudo ip route replace default via {q(link['gateway'])} dev {q(link['wan'])} metric {metric}",timeout=15)
        else:
            action_step(actions,f"WAN DHCP {link['wan']}",f"sudo dhclient -r {q(link['wan'])} >/dev/null 2>&1 || true; sudo dhclient {q(link['wan'])}",critical=False,timeout=25)
        wan_private=runtime_iface_ip(link['wan'])
        wan_public=runtime_iface_public_ip(link['wan'])
        wan_bw=runtime_iface_bw(link['wan'])
        wan_mac=open(f"/sys/class/net/{link['wan']}/address",encoding='utf-8').read().strip() if os.path.exists(f"/sys/class/net/{link['wan']}/address") else 'N/D'
        lan_mac=open(f"/sys/class/net/{link['lan']}/address",encoding='utf-8').read().strip() if os.path.exists(f"/sys/class/net/{link['lan']}/address") else 'N/D'
        for offset in range(link['vlans']):
            vlan_id=link['start']+offset
            octet=link['base']+offset
            access=link['lan_mode']=='access'
            vlan=link['lan'] if access else f"v{link['idx']}_{vlan_id}"
            subnet=f"{link['segment']}.{octet}.0/24"
            if not access:
                action_step(actions,f'Eliminar {vlan} si existe',f'sudo ip link del {q(vlan)} 2>/dev/null || true',critical=False,timeout=5)
                action_step(actions,f'Crear {vlan}',f"sudo ip link add link {q(link['lan'])} name {q(vlan)} type vlan id {vlan_id}",timeout=10)
            address=f"{link['segment']}.{octet}.1/24"
            action_step(actions,f'Asignar IP {vlan}',f"sudo ip addr replace {q(address)} dev {q(vlan)}",timeout=10)
            action_step(actions,f'Activar {vlan}',f'sudo ip link set {q(vlan)} up',timeout=5)
            control.append(vlan)
            meta[vlan]={
                'label':f"{'Acceso sin etiqueta' if access else f'VLAN {vlan_id}'} ({link['lan']} -> {link['wan']})",
                'lan_mode':link['lan_mode'],
                'bridge':'','role':'L3/NAT','peer':link['wan'],'mac':wan_mac,
                'wan':link['wan'],'lan':link['lan'],'wan_private':wan_private,
                'wan_public':wan_public,'wan_bw':wan_bw,'subnet':subnet,
                'lan_mac':lan_mac,'wan_addr_mode':link['mode'],
                'wan_cidr':link['cidr'],'wan_gateway':link['gateway']
            }
            nat_rules.append((link['wan'],subnet))
            dhcp_rows.append((link['segment'],octet,vlan))
    configure_runtime_dhcp(dhcp_rows,actions)
    configure_runtime_nat(nat_rules,actions)
    return {'control':control,'meta':meta,'links':links}

# Crea los puentes y conecta las interfaces indicadas por el borrador.
def apply_runtime_bridge(draft, actions):
    cleanup_runtime_topology(actions)
    configure_runtime_nat([],actions)
    action_step(actions,'Detener DHCP para bridge',f'sudo systemctl stop {q(DHCP_SERVICE)}',critical=False,timeout=12)
    control=[]; meta={}; pairs=[]
    active=[p for p in ((draft.get('bridge') or {}).get('pairs') or []) if p.get('in') or p.get('out')]
    for idx,pair in enumerate(active,1):
        br=f'br_wan{idx}'; inn=pair.get('in'); out=pair.get('out')
        action_step(actions,f'Crear {br}',f'sudo ip link add name {q(br)} type bridge',timeout=10)
        for iface,role,peer in ((inn,'entrada',out),(out,'salida',inn)):
            action_step(actions,f'Preparar {iface}',f'sudo tc qdisc del dev {q(iface)} root 2>/dev/null || true; sudo ip link set {q(iface)} nomaster 2>/dev/null || true; sudo ip link set {q(iface)} up',critical=False,timeout=8)
            action_step(actions,f'Agregar {iface} a {br}',f'sudo ip link set {q(iface)} master {q(br)}',timeout=8)
            mac=open(f'/sys/class/net/{iface}/address',encoding='utf-8').read().strip() if os.path.exists(f'/sys/class/net/{iface}/address') else 'N/D'
            control.append(iface)
            meta[iface]={'label':f'Bridge {idx} - {role} ({iface})','bridge':br,'role':role,'peer':peer,'mac':mac}
        action_step(actions,f'Levantar {br}',f'sudo ip link set {q(br)} up',timeout=5)
        pairs.append({'bridge':br,'in':inn,'out':out})
    return {'control':control,'meta':meta,'pairs':pairs}

# Coordina la aplicación de la topología recibida desde ReactUI.
def apply_reactui_runtime(draft):
    global CONTROL_INTERFACES,VLAN_INTERFACES,INTERFACE_META,TOPOLOGY_MODE
    actions=[]
    result=validate_reactui_draft(draft)
    if not result['ok']:
        result['message']='Parametros rechazados por validacion.'
        return result
    draft=merge_hidden_telegram_secrets(draft, load_prebeta_draft())
    try:
        if draft.get('topology') == 'bridge':
            runtime=apply_runtime_bridge(draft,actions)
            TOPOLOGY_MODE='bridge'
        else:
            runtime=apply_runtime_nat(draft,actions)
            TOPOLOGY_MODE='nat'
        CONTROL_INTERFACES=runtime.get('control',[])
        VLAN_INTERFACES=CONTROL_INTERFACES
        INTERFACE_META=runtime.get('meta',{})
        write_prebeta_draft(draft)
        write_runtime_config(draft,runtime)
        result.update({'ok':True,'applied':True,'actions':actions,'controlInterfaces':CONTROL_INTERFACES,'meta':INTERFACE_META,'message':'Parametros aplicados en tiempo real.'})
    except Exception as e:
        logger.exception('Aplicacion runtime ReactUI fallo')
        result.update({'ok':False,'applied':False,'actions':actions,'message':'La aplicacion runtime fallo; revisa la accion marcada en rojo.','error':str(e)})
    return result

@app.route('/api/reactui/validate',methods=['POST'])
# Comprueba los campos y la coherencia de la topología propuesta por ReactUI.
def reactui_validate():
    draft=request.get_json(force=True,silent=True) or {}
    result=validate_reactui_draft(draft)
    result['message']='Validacion exitosa.' if result['ok'] else 'Validacion con errores.'
    return jsonify(result), (200 if result['ok'] else 400)

@app.route('/api/reactui/plan',methods=['POST'])
# Devuelve la vista previa de los cambios de la topología propuesta.
def reactui_plan():
    draft=request.get_json(force=True,silent=True) or {}
    result=validate_reactui_draft(draft)
    result['message']='Plan de despliegue generado.' if result['ok'] else 'Plan bloqueado por validacion.'
    result['note']='Pre-beta: este endpoint enumera y valida cambios. La aplicacion destructiva queda bloqueada hasta estabilizar ReactUI.'
    return jsonify(result), (200 if result['ok'] else 400)

@app.route('/api/reactui/submit',methods=['POST'])
# Valida y aplica los parámetros enviados por el editor.
def reactui_submit():
    draft=request.get_json(force=True,silent=True) or {}
    try:
        result=apply_reactui_runtime(draft)
        return jsonify(result), (200 if result.get('ok') else 400)
    except Exception as e:
        logger.exception('Submit ReactUI fallo')
        return jsonify({'ok':False,'applied':False,'message':'Submit ReactUI fallo durante aplicacion runtime.','error':str(e)}),500

@app.route('/api/reactui/netem',methods=['POST'])
# Aplica los parámetros de latencia, variación y pérdida a la interfaz seleccionada.
def reactui_netem():
    data=request.get_json(force=True,silent=True) or {}
    iface=data.get('iface') or ''
    if iface not in CONTROL_INTERFACES:
        return jsonify({'ok':False,'error':f'Interfaz no controlada por ReactUI: {iface}'}),400
    ok,out=apply_netem(iface,data.get('delay',0),data.get('jitter',0),data.get('loss',0))
    label=INTERFACE_META.get(iface,{}).get('label',iface) if isinstance(INTERFACE_META,dict) else iface
    payload={'ok':ok,'iface':iface,'message':f'Inyeccion aplicada en {label}.' if ok else f'Error aplicando en {label}.','verification':out,'stats':collect().get(iface,{})}
    return jsonify(payload), (200 if ok else 400)

@app.route('/api/prebeta/daemon/restart',methods=['POST'])
# Solicita desde el panel el reinicio de uno de los servicios admitidos.
def prebeta_daemon_restart():
    data=request.get_json(force=True,silent=True) or {}
    service=data.get('service','')
    allowed={'wansim.service','wansim-l2-persist.service','isc-dhcp-server','dhcpd','iptables'}
    if service not in allowed:
        return jsonify({'ok':False,'error':'Servicio no permitido'}),400
    ok,out=run(f'sudo systemctl restart {service}')
    return jsonify({'ok':ok,'message':f'Restart enviado a {service}' if ok else out})

@app.route('/api/prebeta/telegram/validate',methods=['POST'])
# Verifica con Telegram las credenciales del bot configurado.
def prebeta_telegram_validate():
    data=request.get_json(force=True,silent=True) or {}
    token=(data.get('token') or TELEGRAM_TOKEN or '').strip()
    chat_id=(data.get('chatId') or TELEGRAM_CHAT_ID or '').strip()
    if token == '__hidden__' or chat_id == '__hidden__':
        bots=(load_prebeta_draft().get('telegram') or {}).get('bots') or []
        try:
            idx=int(data.get('index',0))
        except Exception:
            idx=0
        stored=bots[idx] if 0 <= idx < len(bots) else {}
        if token == '__hidden__':
            token=(stored.get('token') or TELEGRAM_TOKEN or '').strip()
        if chat_id == '__hidden__':
            chat_id=(stored.get('chatId') or TELEGRAM_CHAT_ID or '').strip()
    if not token:
        return jsonify({'ok':False,'error':'Token requerido'}),400
    try:
        r=requests.get(f'https://api.telegram.org/bot{token}/getMe',timeout=12)
        if not r.ok: return jsonify({'ok':False,'error':r.text}),400
        bot=r.json().get('result',{}).get('username','bot')
        if chat_id:
            c=requests.get(f'https://api.telegram.org/bot{token}/getChat',params={'chat_id':chat_id},timeout=12)
            if not c.ok: return jsonify({'ok':False,'error':c.text}),400
        return jsonify({'ok':True,'message':f'Telegram sincronizado con @{bot}.'})
    except Exception as e:
        return jsonify({'ok':False,'error':str(e)}),400

@app.route('/api/prebeta/telegram/reveal',methods=['POST'])
# Verifica la contraseña y devuelve los datos de Telegram solicitados.
def prebeta_telegram_reveal():
    data=request.get_json(force=True,silent=True) or {}
    if not verify_linux_password(data.get('password') or ''):
        return jsonify({'ok':False,'error':'Password Linux invalido o no verificable.'}),403
    draft=load_prebeta_draft()
    return jsonify({'ok':True,'message':'Credenciales Telegram reveladas para edicion local.','bots':(draft.get('telegram') or {}).get('bots') or []})

@app.route('/')
# Renderiza las estadísticas de interfaz y los perfiles rápidos de emulación.
def dashboard():
    s=collect(); chart=json.dumps([{'iface':i,'label':s[i].get('label',i),'stats':s[i]} for i in CONTROL_INTERFACES])
    q=[('100ms',100,0,0),('300ms',300,0,0),('500ms',500,0,0),('J50',0,50,0),('J100',0,100,0),('J200',0,200,0),('Loss1%',0,0,1),('Loss5%',0,0,5),('Loss10%',0,0,10)]
    return render_template_string(TEMPLATE,interfaces=CONTROL_INTERFACES,stats=s,chart=chart,quicks=q)

@app.route('/configure',methods=['POST'])
# Procesa desde el formulario la aplicación o retirada de la emulación.
def configure():
    try:
        i=request.form.get('iface') or request.form.get('vlan'); a=request.form.get('action')
        if a=='reset_all':
            errs=[]
            for t in CONTROL_INTERFACES:
                ok,out=run(f'sudo tc qdisc del dev {iface_ok(t)} root 2>/dev/null || true')
                if not ok and 'No such file' not in out and 'Invalid argument' not in out: errs.append(f'{t}:{out}')
            flash('Restablecido todo.' if not errs else 'Errores: '+' | '.join(errs),'success' if not errs else 'danger'); return redirect(url_for('dashboard'))
        if i not in CONTROL_INTERFACES: flash(f'Interfaz inválida: {i}','danger'); return redirect(url_for('dashboard'))
        label=INTERFACE_META.get(i,{}).get('label',i) if isinstance(INTERFACE_META,dict) else i
        if a=='reset':
            ok,out=run(f'sudo tc qdisc del dev {iface_ok(i)} root 2>/dev/null || true'); flash(f'Restablecido {label}.' if ok or 'No such file' in out or 'Invalid argument' in out else f'Error {label}: {out}','success' if ok or 'No such file' in out or 'Invalid argument' in out else 'danger'); return redirect(url_for('dashboard'))
        if a=='apply':
            d=to_number(request.form.get('delay',0) or 0,'delay',0.0)
            j=to_number(request.form.get('jitter',0) or 0,'jitter',0.0)
            l=to_number(request.form.get('loss',0) or 0,'pérdida',0.0,100.0)
            ok,out=apply_netem(i,d,j,l); flash(f'Aplicado en {label}: delay={tc_num(d)}ms jitter={tc_num(j)}ms pérdida={tc_num(l)}%. Verificación: {out}' if ok else f'Error en {label}: {out}','success' if ok else 'danger'); return redirect(url_for('dashboard'))
        flash(f'Acción no soportada: {a}','warning'); return redirect(url_for('dashboard'))
    except Exception as e:
        logger.exception('Error en /configure'); flash(f'Error interno controlado: {e}','danger'); return redirect(url_for('dashboard'))

if __name__=='__main__':
    ssl_context=(TLS_CERT_FILE,TLS_KEY_FILE) if HTTPS_ENABLED and TLS_CERT_FILE and TLS_KEY_FILE else None
    app.run(host='0.0.0.0',port=app.config['PORT'],ssl_context=ssl_context)
EOF

# Configurar permisos del archivo del dashboard
log_message "DEBUG" "Configurando permisos para $WANSIM_DASHBOARD..."
if ! chmod 755 "$WANSIM_DASHBOARD"; then
    log_message "ERROR" "No se pudo establecer permisos para $WANSIM_DASHBOARD."
    echo "${COLOR_ERROR}No se pudo establecer permisos para $WANSIM_DASHBOARD. Revisa con 'ls -l $WANSIM_DASHBOARD'.${COLOR_RESET}"
    exit 1
fi
if ! chown "$CURRENT_USER:$CURRENT_USER" "$WANSIM_DASHBOARD"; then
    log_message "ERROR" "No se pudo cambiar propietario de $WANSIM_DASHBOARD."
    echo "${COLOR_ERROR}No se pudo cambiar propietario de $WANSIM_DASHBOARD. Revisa con 'ls -l $WANSIM_DASHBOARD'.${COLOR_RESET}"
    exit 1
fi
log_message "OK" "wansim_dashboard.py generado."

# Verificar sintaxis del script Python
log_message "DEBUG" "Verificando sintaxis de $WANSIM_DASHBOARD..."
if ! "$PYTHON_BIN" -m py_compile "$WANSIM_DASHBOARD"; then
    log_message "ERROR" "Error de sintaxis en $WANSIM_DASHBOARD."
    echo "${COLOR_ERROR}Error de sintaxis en $WANSIM_DASHBOARD. Revisa con '$PYTHON_BIN -m py_compile $WANSIM_DASHBOARD'.${COLOR_RESET}"
    exit 1
fi
log_message "OK" "Sintaxis de $WANSIM_DASHBOARD verificada."

# Reemplazar placeholders en el archivo Python de forma segura
log_message "DEBUG" "Reemplazando placeholders en $WANSIM_DASHBOARD con reemplazo seguro..."
HTTPS_ENABLED=0
if [ "${ENABLE_HTTPS:-n}" = "s" ] && [ -n "${TLS_CERT_FILE:-}" ] && [ -n "${TLS_KEY_FILE:-}" ]; then
    HTTPS_ENABLED=1
fi
export TELEGRAM_TOKEN TELEGRAM_CHAT_ID TELEGRAM_ENABLED PYTHON_VLAN_LIST PYTHON_INTERFACE_META DASHBOARD_PORT WANSIM_VERSION NETEM_STATE_FILE HTTPS_ENABLED TLS_CERT_FILE TLS_KEY_FILE TLS_DIR TLS_ENABLE_FILE CONFIG_FILE PREBETA_STATE_FILE DHCP_SERVICE DHCP_DEFAULT_FILE IPTABLES_SAVE_FILE TOPOLOGY_MODE CURRENT_USER
if ! "$PYTHON_BIN" - "$WANSIM_DASHBOARD" <<'PYREPLACE'
import json
import os
import sys
from pathlib import Path

# Convierte la variable de entorno JSON al formato que espera el panel.
def normalize_json_env(name, fallback):
    value = os.environ.get(name, fallback)
    try:
        json.loads(value)
        return value
    except json.JSONDecodeError:
        # Defensa específica: corrige llaves de cierre extra al final del JSON.
        candidate = value
        while candidate.endswith('}'):
            candidate = candidate[:-1]
            try:
                json.loads(candidate)
                return candidate
            except json.JSONDecodeError:
                continue
        raise

path = Path(sys.argv[1])
text = path.read_text()
py_vlan_list = normalize_json_env("PYTHON_VLAN_LIST", "[]")
py_interface_meta = normalize_json_env("PYTHON_INTERFACE_META", "{}")
replacements = {
    "__DASHBOARD_PORT__": os.environ.get("DASHBOARD_PORT", "5000"),
    "__PYTHON_VLAN_LIST_LITERAL__": json.dumps(py_vlan_list),
    "__PYTHON_INTERFACE_META_LITERAL__": json.dumps(py_interface_meta),
    "__TELEGRAM_TOKEN_LITERAL__": json.dumps(os.environ.get("TELEGRAM_TOKEN", "")),
    "__TELEGRAM_CHAT_ID_LITERAL__": json.dumps(os.environ.get("TELEGRAM_CHAT_ID", "")),
    "__TELEGRAM_ENABLED__": os.environ.get("TELEGRAM_ENABLED", "0"),
    "__HTTPS_ENABLED__": os.environ.get("HTTPS_ENABLED", "0"),
    "__TLS_CERT_FILE_LITERAL__": json.dumps(os.environ.get("TLS_CERT_FILE", "")),
    "__TLS_KEY_FILE_LITERAL__": json.dumps(os.environ.get("TLS_KEY_FILE", "")),
    "__TLS_DIR_LITERAL__": json.dumps(os.environ.get("TLS_DIR", "")),
    "__TLS_ENABLE_FILE_LITERAL__": json.dumps(os.environ.get("TLS_ENABLE_FILE", "")),
    "__CONFIG_FILE_LITERAL__": json.dumps(os.environ.get("CONFIG_FILE", "")),
    "__PREBETA_STATE_FILE_LITERAL__": json.dumps(os.environ.get("PREBETA_STATE_FILE", "")),
    "__DHCP_SERVICE_LITERAL__": json.dumps(os.environ.get("DHCP_SERVICE", "")),
    "__DHCP_DEFAULT_FILE_LITERAL__": json.dumps(os.environ.get("DHCP_DEFAULT_FILE", "")),
    "__IPTABLES_SAVE_FILE_LITERAL__": json.dumps(os.environ.get("IPTABLES_SAVE_FILE", "")),
    "__TOPOLOGY_MODE_LITERAL__": json.dumps(os.environ.get("TOPOLOGY_MODE", "")),
    "__CURRENT_USER_LITERAL__": json.dumps(os.environ.get("CURRENT_USER", "")),
    "__NETEM_STATE_FILE__": os.environ.get("NETEM_STATE_FILE", os.path.expanduser("~/wansim_netem_state.json")),
    "__WANSIM_VERSION__": os.environ.get("WANSIM_VERSION", "2.0.4-prebeta"),
}
for key, value in replacements.items():
    text = text.replace(key, value)
path.write_text(text)
PYREPLACE
then
    log_message "ERROR" "No se pudieron reemplazar placeholders en $WANSIM_DASHBOARD."
    echo "${COLOR_ERROR}No se pudo modificar $WANSIM_DASHBOARD. Revisa permisos con 'ls -l $WANSIM_DASHBOARD'.${COLOR_RESET}"
    exit 1
fi

log_message "DEBUG" "Validando sintaxis final de $WANSIM_DASHBOARD después de reemplazos..."
if ! "$PYTHON_BIN" -m py_compile "$WANSIM_DASHBOARD"; then
    log_message "ERROR" "Error de sintaxis final en $WANSIM_DASHBOARD después de reemplazar variables."
    echo "${COLOR_ERROR}Error de sintaxis final en $WANSIM_DASHBOARD. Revisa con '$PYTHON_BIN -m py_compile $WANSIM_DASHBOARD' y 'nl -ba $WANSIM_DASHBOARD | sed -n \"1,40p\"'.${COLOR_RESET}"
    exit 1
fi
log_message "OK" "Placeholders reemplazados y sintaxis final verificada en $WANSIM_DASHBOARD."
}
