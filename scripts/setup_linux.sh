#!/bin/bash
# =============================================================================
# SETUP AUTOMÁTICO DA MÁQUINA VFS NO LINUX (Ubuntu 24.04)
# =============================================================================
# Uso (no servidor Linux fresco):
#   curl -fsSL https://raw.githubusercontent.com/adilsonvictorav858-sudo/vfs-maquina/main/scripts/setup_linux.sh | bash
# =============================================================================
set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

log() { echo -e "${GREEN}[setup]${NC} $1"; }
warn() { echo -e "${YELLOW}[setup]${NC} $1"; }
err() { echo -e "${RED}[erro]${NC} $1"; }

if [[ $EUID -ne 0 ]]; then
   err "Este script tem de correr como root. Faz: sudo $0"
   exit 1
fi

export DEBIAN_FRONTEND=noninteractive
export NEEDRESTART_MODE=a

log "1/8  Actualizar pacotes do sistema..."
apt-get update -qq
# upgrade saltado para não demorar — o essencial é instalar o que precisamos

log "2/8  Instalar Xvfb + fontes + libs básicas (sem libs do Chrome, que vêm com o .deb)..."
apt-get install -y -qq \
  xvfb x11-xserver-utils x11-utils \
  fonts-liberation fonts-noto-color-emoji \
  curl wget gnupg ca-certificates git ffmpeg \
  python3 python3-pip python3-venv python3-dev build-essential \
  dbus dbus-x11 \
  libgl1-mesa-dri libglx-mesa0 libglu1-mesa mesa-utils \
  || { err "falha a instalar pacotes base"; exit 1; }

log "3/8  Instalar Google Chrome (traz as próprias dependências)..."
if ! command -v google-chrome >/dev/null 2>&1; then
    wget -q -O /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
    apt-get install -y -qq /tmp/chrome.deb || apt-get install -y -f -qq
    rm -f /tmp/chrome.deb
fi
CHROME_VERSION=$(google-chrome --version 2>/dev/null || echo "falha")
log "     ✓ $CHROME_VERSION"

log "4/8  Criar utilizador 'vfs' (sem sudo)..."
if ! id vfs >/dev/null 2>&1; then
    useradd -m -s /bin/bash vfs
fi

log "5/8  Clonar repo em /opt/vfs-maquina..."
if [[ ! -d /opt/vfs-maquina ]]; then
    git clone https://github.com/adilsonvictorav858-sudo/vfs-maquina.git /opt/vfs-maquina
else
    cd /opt/vfs-maquina && git pull
fi
chown -R vfs:vfs /opt/vfs-maquina

log "6/8  Instalar deps Python (como vfs)..."
sudo -u vfs bash <<'EOF'
cd /opt/vfs-maquina
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip -q
pip install -q -r requirements.txt
EOF

log "7/8  Criar serviço systemd 'xvfb' (display virtual :99)..."
cat > /etc/systemd/system/xvfb.service <<'EOF'
[Unit]
Description=Xvfb virtual display for VFS machine
After=network.target

[Service]
Type=simple
User=vfs
Environment=DISPLAY=:99
ExecStart=/usr/bin/Xvfb :99 -screen 0 1920x1080x24 -ac +extension GLX +render -noreset
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable xvfb
systemctl restart xvfb
sleep 2
if systemctl is-active --quiet xvfb; then
    log "     ✓ Xvfb a correr no :99"
else
    err "     Xvfb falhou — ver 'systemctl status xvfb'"
fi

log "8/8  Testar que Chrome arranca no Xvfb..."
if sudo -u vfs DISPLAY=:99 timeout 15 google-chrome --headless=new --disable-gpu --no-sandbox \
     --dump-dom https://example.com 2>/dev/null | grep -q "Example Domain"; then
    log "     ✓ Chrome arranca e carrega páginas"
else
    warn "     Chrome teste falhou (pode ser só o teste — o facial em si pode funcionar)"
fi

echo
log "═══════════════════════════════════════════════════════════════"
log "  PRONTO! Próximos passos:"
log "═══════════════════════════════════════════════════════════════"
echo
echo "  1) Entrar como utilizador vfs:"
echo "       sudo -iu vfs"
echo "       cd /opt/vfs-maquina"
echo "       source .venv/bin/activate"
echo
echo "  2) Criar config.json e contas.json (vou enviar o conteúdo):"
echo "       nano config.json"
echo "       nano contas.json"
echo
echo "  3) Correr (teste com 1 cliente):"
echo "       export DISPLAY=:99"
echo "       python3 maquina.py --max 1 --facial 1"
echo
log "Tudo instalado em /opt/vfs-maquina."
log "Display virtual Xvfb :99 a correr sempre (sobrevive reboot)."
