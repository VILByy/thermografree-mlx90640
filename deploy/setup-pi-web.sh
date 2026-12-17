#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
owner="$(id -un)"
env_dir="${HOME}/.config/thermografree"
env_file="${env_dir}/web.env"
data_dir="${project_dir}/server-data"
service_file="/etc/systemd/system/thermografree-web.service"

python3 -c 'import sys; assert sys.version_info >= (3, 11), "Python 3.11+ required"'
python3 -m venv "${project_dir}/.venv"
"${project_dir}/.venv/bin/python" -m pip install -e "${project_dir}[archive]"
install -d -m 700 "${env_dir}" "${data_dir}"

if [[ ! -f "${env_file}" ]]; then
  token="$("${project_dir}/.venv/bin/python" -c 'import secrets; print(secrets.token_urlsafe(32))')"
  umask 077
  cat > "${env_file}" <<EOF
THERMOGRAFREE_ARCHIVE_TOKEN=${token}
THERMOGRAFREE_ARCHIVE_ROOT=${data_dir}
THERMOGRAFREE_ARCHIVE_HOST=0.0.0.0
THERMOGRAFREE_ARCHIVE_PORT=8765
EOF
fi
chmod 600 "${env_file}"

service="$(mktemp)"
trap 'rm -f "${service}"' EXIT
cat > "${service}" <<EOF
[Unit]
Description=Thermografree LAN web panel
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=${owner}
WorkingDirectory=${project_dir}
EnvironmentFile=${env_file}
ExecStart=${project_dir}/.venv/bin/thermografree-archive
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
EOF

sudo install -m 644 "${service}" "${service_file}"
sudo systemctl daemon-reload
sudo systemctl enable --now thermografree-web.service
sudo systemctl restart thermografree-web.service

echo "Служба: $(systemctl is-active thermografree-web.service)"
echo "IP Raspberry Pi: $(hostname -I)"
echo "Порт: 8765"
echo "Токен хранится в ${env_file} (права 600)."
