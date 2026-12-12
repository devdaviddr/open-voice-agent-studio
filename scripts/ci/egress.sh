#!/bin/sh
# Offline guard for CI (#139, product FR-18 / AC-18): "fully local" is enforced, not assumed.
#
#   egress.sh block    reject (and log) every new connection from a Docker container to a public
#                      address; private ranges stay open so the stack can talk to itself
#   egress.sh report   fail if any container tried to reach a public address, and say where
#   egress.sh netns CMD...
#                      run CMD as the calling user in a fresh network namespace that has no route
#                      out: loopback plus one private dummy address (aiortc needs a non-loopback
#                      host candidate for its WebRTC loopback)
#
# Linux only, needs sudo (GitHub-hosted runners have both). Run `block` after images are built and
# models are fetched: that download is the one allowed network use, and it is explicit.
set -eu

TAG=OVAS-EGRESS
PRIVATE="10.0.0.0/8 172.16.0.0/12 192.168.0.0/16"

case "${1:-}" in
block)
  # DOCKER-USER sees traffic forwarded from containers; rules are inserted top-first, so the
  # final order is: established, private ranges, log, reject.
  sudo iptables -I DOCKER-USER 1 -j REJECT
  sudo iptables -I DOCKER-USER 1 -m conntrack --ctstate NEW -j LOG --log-prefix "$TAG "
  for net in $PRIVATE; do sudo iptables -I DOCKER-USER 1 -d "$net" -j RETURN; done
  sudo iptables -I DOCKER-USER 1 -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
  sudo iptables -L DOCKER-USER -n -v
  # Record DNS lookups from here on, so a blocked address can be traced to a hostname. Containers
  # resolve through dockerd, so their lookups show up on the host's resolver.
  sudo sh -c "nohup tcpdump -i any -n -l udp port 53 > /tmp/$TAG-dns.log 2>&1 &"
  ;;
report)
  hits=$(sudo iptables -L DOCKER-USER -n -v -x | awk -v t="$TAG" '$0 ~ t {print $1; exit}')
  if [ "${hits:-0}" -gt 0 ]; then
    echo "::error::$hits outbound connection attempt(s) from containers while offline:"
    sudo dmesg | grep "$TAG" | sed -E 's/.*(SRC=[^ ]+ DST=[^ ]+).*(PROTO=[^ ]+).*(DPT=[0-9]+).*/  \1 \2 \3/' | sort | uniq -c
    echo "Hostnames looked up while offline (from DNS):"
    grep -oE ' (A|AAAA)\? [^ ]+' "/tmp/$TAG-dns.log" | awk '{print "  " $2}' | sort | uniq -c | sort -rn | head -40 || true
    echo "Containers by address:"
    for c in $(docker ps -q); do
      docker inspect -f '  {{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}{{.Name}}' "$c"
    done
    exit 1
  fi
  echo "No outbound connection attempts from containers."
  ;;
netns)
  shift
  user=$(id -un)
  # Expand the caller's environment now; sudo would reset it.
  exec sudo unshare --net -- sh -c '
    ip link set lo up
    ip link add dummy0 type dummy
    ip addr add 10.203.0.1/24 dev dummy0
    ip link set dummy0 up
    user=$1; path=$2; home=$3; shift 3
    exec sudo -u "$user" env PATH="$path" HOME="$home" UV_OFFLINE=1 "$@"
  ' netns "$user" "$PATH" "$HOME" "$@"
  ;;
*)
  echo "usage: $0 block | report | netns CMD..." >&2
  exit 2
  ;;
esac
