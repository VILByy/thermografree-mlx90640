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

if [[ ! -f "${env_file}" ]] || ! grep -q '^THERMOGRAFREE_DEVICE_TOKEN=' "${env_file}" || ! grep -q '^THERMOGRAFREE_WEB_PASSWORD_HASH=' "${env_file}"; then
  if [[ ! -t 0 ]]; then
    echo "Для установки пароля панели запустите скрипт в интерактивном терминале." >&2
    exit 1
  fi
  while true; do
    read -r -s -p "Новый пароль панели (не менее 12 символов): " panel_password
    echo
    read -r -s -p "Повторите пароль: " panel_password_confirm
    echo
    if [[ "${panel_password}" != "${panel_password_confirm}" ]]; then
      echo "Пароли не совпадают."
    elif [[ ${#panel_password} -lt 12 ]]; then
      echo "Пароль должен содержать не менее 12 символов."
    else
      break
    fi
  done
  device_token="$("${project_dir}/.venv/bin/python" -c 'import secrets; print(secrets.token_urlsafe(32))')"
  password_hash="$(printf '%s' "${panel_password}" | "${project_dir}/.venv/bin/python" -m thermografree.auth)"
  unset panel_password panel_password_confirm
  umask 077
  cat > "${env_file}" <<EOF
THERMOGRAFREE_DEVICE_TOKEN=${device_token}
THERMOGRAFREE_WEB_PASSWORD_HASH='${password_hash}'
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
echo "Токен устройства и хеш пароля панели хранятся в ${env_file} (права 600)."
