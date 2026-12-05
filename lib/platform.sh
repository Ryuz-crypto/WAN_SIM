#!/usr/bin/env bash
# Shared platform helpers for the V1 installer and the V2 host agent.

# Expone la información de la plataforma en formato JSON.
wansim_platform_json() {
    local os_id="unknown"
    local os_version="unknown"
    local manager="unknown"

    if [ -r /etc/os-release ]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        os_id="${ID:-unknown}"
        os_version="${VERSION_ID:-unknown}"
    fi
    if command -v apt-get >/dev/null 2>&1; then manager="apt"; fi
    if command -v dnf >/dev/null 2>&1; then manager="dnf"; fi
    if command -v yum >/dev/null 2>&1; then manager="yum"; fi
    printf '{"os":"%s","version":"%s","package_manager":"%s"}\n' "$os_id" "$os_version" "$manager"
}

# Detiene la ejecución cuando falta una herramienta necesaria.
wansim_require_command() {
    command -v "$1" >/dev/null 2>&1 || {
        printf 'Falta el comando requerido: %s\n' "$1" >&2
        return 1
    }
}

# Identifica la distribución Linux y su familia de paquetes.
detect_platform() {
    if [ -f /etc/os-release ]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        case "${ID_LIKE:-$ID}" in
            *debian*|*ubuntu*)
                OS_FAMILY="debian"
                ;;
            *rhel*|*fedora*|*centos*|*rocky*)
                OS_FAMILY="rhel"
                ;;
            *)
                OS_FAMILY="${ID:-unknown}"
                ;;
        esac
    fi

    if command -v apt-get >/dev/null 2>&1; then
        PKG_MANAGER="apt"
        OS_FAMILY="debian"
        DHCP_SERVICE="isc-dhcp-server"
        DHCP_DEFAULT_FILE="/etc/default/isc-dhcp-server"
        IPTABLES_SAVE_FILE="/etc/iptables/rules.v4"
    elif command -v dnf >/dev/null 2>&1; then
        PKG_MANAGER="dnf"
        [ -z "$OS_FAMILY" ] && OS_FAMILY="rhel"
        DHCP_SERVICE="dhcpd"
        DHCP_DEFAULT_FILE="/etc/sysconfig/dhcpd"
        IPTABLES_SAVE_FILE="/etc/sysconfig/iptables"
    elif command -v yum >/dev/null 2>&1; then
        PKG_MANAGER="yum"
        [ -z "$OS_FAMILY" ] && OS_FAMILY="rhel"
        DHCP_SERVICE="dhcpd"
        DHCP_DEFAULT_FILE="/etc/sysconfig/dhcpd"
        IPTABLES_SAVE_FILE="/etc/sysconfig/iptables"
    else
        log_message "ERROR" "No se encontró apt-get, dnf ni yum."
        echo "${COLOR_ERROR}Sistema no soportado: se requiere apt-get, dnf o yum.${COLOR_RESET}"
        exit 1
    fi

    log_message "OK" "Plataforma detectada: familia=$OS_FAMILY gestor=$PKG_MANAGER dhcp=$DHCP_SERVICE"
}
# Consulta al gestor de paquetes si el paquete ya está instalado.
pkg_installed() {
    local dep="$1"
    case "$PKG_MANAGER" in
        apt) dpkg -l | grep -qw "$dep" ;;
        dnf|yum) rpm -q "$dep" >/dev/null 2>&1 ;;
        *) return 1 ;;
    esac
}
# Actualiza el índice del gestor de paquetes de la distribución.
pkg_update() {
    case "$PKG_MANAGER" in
        apt) sudo apt-get update ;;
        dnf) sudo dnf makecache -y ;;
        yum) sudo yum makecache -y ;;
    esac
}
# Prepara respuestas de debconf para la instalación desatendida.
preseed_debian_package() {
    local dep="$1"
    case "$dep" in
        iptables-persistent|netfilter-persistent)
            if command -v debconf-set-selections >/dev/null 2>&1; then
                log_message "INFO" "Preaprobando dialogos de $dep para instalacion no interactiva..."
                {
                    echo "iptables-persistent iptables-persistent/autosave_v4 boolean true"
                    echo "iptables-persistent iptables-persistent/autosave_v6 boolean true"
                } | sudo debconf-set-selections || true
            fi
            ;;
    esac
}
# Instala los paquetes solicitados con el gestor disponible.
pkg_install() {
    local dep="$1"
    case "$PKG_MANAGER" in
        apt)
            preseed_debian_package "$dep"
            sudo apt-get install -y \
                -o Dpkg::Options::="--force-confdef" \
                -o Dpkg::Options::="--force-confold" \
                "$dep"
            ;;
        dnf) sudo dnf install -y "$dep" ;;
        yum) sudo yum install -y "$dep" ;;
    esac
}
# Selecciona las dependencias que corresponden a la distribución.
set_dependency_list() {
    if [ "$PKG_MANAGER" = "apt" ]; then
        DEPENDENCIES=("python3" "python3-venv" "python3-pip" "iproute2" "ifstat" "qrencode" "net-tools" "vlan" "sudo" "lsof" "isc-dhcp-server" "isc-dhcp-client" "iptables-persistent")
        LOCK_FILES=("/var/lib/dpkg/lock-frontend" "/var/lib/apt/lists/lock" "/var/cache/apt/archives/lock")
    else
        DEPENDENCIES=("python3" "python3-pip" "iproute" "ifstat" "qrencode" "net-tools" "sudo" "lsof" "dhcp-server" "dhcp-client" "iptables-services")
        LOCK_FILES=()
    fi
}

