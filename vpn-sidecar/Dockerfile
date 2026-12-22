FROM alpine:3.20

# openvpn    — VPN tunnel
# iproute2   — ip link show tun0 (readiness probe)
# bash       — entrypoint script
# tinyproxy  — HTTP/HTTPS CONNECT proxy; replaces microsocks which crashes on
#              Alpine/musl libc when resolving hostnames via VPN-pushed DNS.
# setpriv    — starts OpenVPN as aistvpn with only the network capabilities it needs
# iptables   — keeps OpenVPN's and the proxy's connections off the platform network
RUN apk add --no-cache openvpn iproute2 bash tinyproxy setpriv iptables \
 # A tenant-supplied profile may name any plugin; with none in the image there is nothing to load.
 && rm -rf /usr/lib/openvpn/plugins \
 # OpenVPN's own user, with a uid no builder sharing the network namespace is likely to run as:
 # a file a profile makes OpenVPN write can never be one root later runs.
 && adduser -D -H -s /sbin/nologin -u 64117 aistvpn \
 # The proxy's own user: its connections carry their own network limits, apart from OpenVPN's.
 && adduser -D -H -s /sbin/nologin -u 64118 aistproxy

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# HTTP proxy port — accessible by container name on shared Docker network
EXPOSE 1080

ENTRYPOINT ["/entrypoint.sh"]
