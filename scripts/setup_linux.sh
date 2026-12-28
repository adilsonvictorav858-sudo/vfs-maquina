#!/bin/bash
# =============================================================================
# SETUP AUTOMÁTICO DA MÁQUINA VFS NO LINUX (Ubuntu 24.04)
# =============================================================================
# Uso (no servidor Linux fresco):
#   curl -fsSL https://raw.githubusercontent.com/adilsonvictorav858-sudo/vfs-maquina/main/scripts/setup_linux.sh | bash
# ou:
#   wget https://raw.githubusercontent.com/adilsonvictorav858-sudo/vfs-maquina/main/scripts/setup_linux.sh
#   chmod +x setup_linux.sh && ./setup_linux.sh
#
# O script:
#   1. Instala Chrome, Xvfb (display virtual), Python 3.12+ e dependências
#   2. Clona o repo para /opt/vfs-maquina
#   3. Cria serviço systemd 'xvfb' (display virtual a correr sempre)
#   4. Prepara utilizador 'vfs' para correr a máquina (não-root)
#   5. Imprime os passos finais (contas.json, config.json, correr)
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

log "1/8  Actualizar pacotes do sistema..."
apt-get update -qq
apt-get upgrade -y -qq

log "2/8  Instalar dependências base (Xvfb, fontes, ffmpeg, build-tools)..."
apt-get install -y -qq \
  xvfb x11-xserver-utils x11-utils \
  fonts-liberation fonts-noto-color-emoji fonts-noto-cjk \
  libnss3 libatk-bridge2.0-0 libxss1 libasound2t64 libatk1.0-0 libcups2 \
  libdrm2 libgbm1 libgtk-3-0 libpango-1.0-0 libxcomposite1 libxdamage1 \
  libxfixes3 libxkbcommon0 libxrandr2 libgconf-2-4 2>/dev/null || \
apt-get install -y -qq \
  xvfb x11-xserver-utils x11-utils \
  fonts-liberation fonts-noto-color-emoji \
  libnss3 libatk-bridge2.0-0 libxss1 libasound2 libatk1.0-0 libcups2 \
  libdrm2 libgbm1 libgtk-3-0 libpango-1.0-0 libxcomposite1 libxdamage1 \
  libxfixes3 libxkbcommon0 libxrandr2

apt-get install -y -qq curl wget gnupg ca-certificates git python3 python3-pip python3-venv ffmpeg

log "3/8  Instalar Google Chrome (estável)..."
if ! command -v google-chrome >/dev/null 2>&1; then
    wget -q -O /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
    apt-get install -y -qq /tmp/chrome.deb
    rm -f /tmp/chrome.deb
fi
CHROME_VERSION=$(google-chrome --version)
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

log "8/8  Pronto! Próximos passos:"
echo
echo "  1) Como utilizador vfs:"
echo "       sudo su - vfs"
echo "       cd /opt/vfs-maquina"
echo "       source .venv/bin/activate"
echo
echo "  2) Criar config.json a partir do exemplo:"
echo "       cp config.example.json config.json"
echo "       nano config.json"
echo
echo "  3) Criar contas.json com as tuas contas kazolau:"
echo "       cp contas.example.json contas.json"
echo "       nano contas.json"
echo
echo "  4) Correr (teste com 1 cliente):"
echo "       export DISPLAY=:99"
echo "       python3 maquina.py --max 1 --facial 1"
echo
echo "  5) Para 50+ agentes (produção):"
echo "       export DISPLAY=:99"
echo "       python3 maquina.py --max 50 --facial 10"
echo
log "Tudo instalado em /opt/vfs-maquina."
log "Display virtual Xvfb :99 a correr sempre (sobrevive reboot)."
