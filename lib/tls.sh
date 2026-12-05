#!/usr/bin/env bash
# TLS: validación y normalización de certificados; sondas de IP pública y ancho de banda.

# Comprueba con OpenSSL el material de certificado recibido.
validate_tls_chain() {
    local cert="$1"
    local key="$2"
    "$PYTHON_BIN" - "$cert" "$key" <<'PYTLSVALID' >/tmp/wansim_tls_validate.log 2>&1
import ssl, sys
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain(sys.argv[1], sys.argv[2])
PYTLSVALID
}
# Instala el certificado PEM y su clave para HTTPS.
install_pem_tls_pair() {
    local cert_src="$1"
    local key_src="$2"
    mkdir -p "$TLS_DIR"
    chmod 700 "$TLS_DIR"
    cp "$cert_src" "$TLS_CERT_FILE"
    cp "$key_src" "$TLS_KEY_FILE"
    chmod 600 "$TLS_CERT_FILE" "$TLS_KEY_FILE"
    chown "$CURRENT_USER:$CURRENT_USER" "$TLS_CERT_FILE" "$TLS_KEY_FILE" 2>/dev/null || true
    validate_tls_chain "$TLS_CERT_FILE" "$TLS_KEY_FILE"
}
# Extrae e instala el certificado y la clave de un contenedor PKCS#12.
install_pfx_tls_pair() {
    local pfx_src="$1"
    local pfx_pass="$2"
    mkdir -p "$TLS_DIR"
    chmod 700 "$TLS_DIR"
    openssl pkcs12 -in "$pfx_src" -clcerts -nokeys -out "$TLS_CERT_FILE" -passin "pass:$pfx_pass" >/tmp/wansim_tls_convert.log 2>&1
    openssl pkcs12 -in "$pfx_src" -nocerts -nodes -out "$TLS_KEY_FILE" -passin "pass:$pfx_pass" >>/tmp/wansim_tls_convert.log 2>&1
    chmod 600 "$TLS_CERT_FILE" "$TLS_KEY_FILE"
    chown "$CURRENT_USER:$CURRENT_USER" "$TLS_CERT_FILE" "$TLS_KEY_FILE" 2>/dev/null || true
    validate_tls_chain "$TLS_CERT_FILE" "$TLS_KEY_FILE"
}
# Convierte a PEM e instala los archivos DER para HTTPS.
install_der_tls_pair() {
    local cert_src="$1"
    local key_src="$2"
    mkdir -p "$TLS_DIR"
    chmod 700 "$TLS_DIR"
    openssl x509 -inform DER -in "$cert_src" -out "$TLS_CERT_FILE" >/tmp/wansim_tls_convert.log 2>&1
    openssl rsa -inform DER -in "$key_src" -out "$TLS_KEY_FILE" >>/tmp/wansim_tls_convert.log 2>&1
    chmod 600 "$TLS_CERT_FILE" "$TLS_KEY_FILE"
    chown "$CURRENT_USER:$CURRENT_USER" "$TLS_CERT_FILE" "$TLS_KEY_FILE" 2>/dev/null || true
    validate_tls_chain "$TLS_CERT_FILE" "$TLS_KEY_FILE"
}
# Consulta la dirección pública de salida a través de la interfaz.
iface_public_ip() {
    local iface="$1"
    local public_ip=""
    for endpoint in "https://api.ipify.org" "https://ifconfig.me/ip" "https://icanhazip.com"; do
        public_ip=$(curl --interface "$iface" -fsS --max-time 6 "$endpoint" 2>/dev/null | tr -d '\r\n ' || true)
        if [[ "$public_ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
            echo "$public_ip"
            return 0
        fi
    done
    echo "N/D"
}
# Sondea el ancho de banda de la interfaz seleccionada.
iface_bw_probe() {
    local iface="$1"
    local bytes_per_sec=""
    bytes_per_sec=$(curl --interface "$iface" -LfsS --max-time 12 -o /dev/null \
        -w '%{speed_download}' "https://speed.cloudflare.com/__down?bytes=10000000" 2>/dev/null || true)
    if [[ "$bytes_per_sec" =~ ^[0-9]+([.][0-9]+)?$ ]]; then
        awk -v bps="$bytes_per_sec" 'BEGIN { printf "%.2f Mbps", (bps*8)/1000000 }'
    else
        echo "N/D"
    fi
}

