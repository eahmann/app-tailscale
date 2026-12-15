#!/usr/bin/env bash
# Run from the root of the packaging checkout, passing the built image tag.
set -euo pipefail
image="${1:?usage: tests/check-image.sh IMAGE}"

# Detect a missing overlay file (including changes added on future rebases).
version=$(sed -n 's/^version: "\(.*\)"$/\1/p' tailscale/config.yaml)
[[ -n "$version" && "$(docker image inspect --format '{{index .Config.Labels "io.hass.version"}}' "$image")" == "$version" ]]
if grep -q '^image:' tailscale/config.yaml; then exit 1; fi
base="v${version%-*}"
git rev-parse --verify "$base" >/dev/null
git diff --name-only "$base" HEAD -- tailscale/rootfs | while read -r file; do
  docker run --rm --network none --entrypoint cat "$image" "/${file#tailscale/rootfs/}" | cmp "$file" -
done

# The fixture modifies files only in the disposable container.
docker run --rm -i --network none --cap-add NET_ADMIN \
  --sysctl net.ipv4.ip_forward=1 --sysctl net.ipv6.conf.all.forwarding=1 \
  --entrypoint /bin/bash "$image" <<'CONTAINER'
set -euo pipefail
mkdir -p /data /tmp/.bashio
printf '%s\n' '{"share_homeassistant":"serve","share_on_port":8443}' > /data/options.json
ip link add tailscale0 type veth peer name peer0
ip link set tailscale0 up
ip link set peer0 up
ip addr add 100.64.0.1/32 dev tailscale0
ip addr add fd7a:115c:a1e0::1/128 dev tailscale0 nodad
# Stand in for Supervisor and the control plane in this disposable container only.
cat > /opt/tailscale <<'EOF'
#!/bin/bash
if [ "$2" = "-4" ]; then echo 100.64.0.1; else echo fd7a:115c:a1e0::1; fi
EOF
cat > /tmp/setup <<'EOF'
bashio::api.supervisor() { true; }
bashio::app.config() { cat /data/options.json; }
bashio::network.ipv4_method() { echo static; }
bashio::network.ipv6_method() { echo static; }
bashio::network.ipv4_address() { echo 192.0.2.1/24; }
bashio::network.ipv6_address() { echo 2001:db8::1/64; }
source /usr/bin/setup-forwarding-to-host "$@"
EOF
bashio /tmp/setup
bashio /tmp/setup
desired=$(bashio /tmp/setup test)
actual=$(remove-forwarding-to-host test)
echo "$actual"
[[ "$desired" == "$actual" && $(echo "$actual" | wc -l) == 6 ]]
[[ ! -e /run/display_error_banner ]]
iptables -t nat -C OUTPUT -d 100.64.0.1 -p tcp ! --dport 8443 -m comment --comment hassio-tailscale-forward -j DNAT --to-destination 192.0.2.1
remove-forwarding-to-host
for cmd in iptables ip6tables; do
  [[ "$($cmd -t nat -S)" != *DNAT* ]]
done
echo 'Image forwarding smoke test passed'
CONTAINER
