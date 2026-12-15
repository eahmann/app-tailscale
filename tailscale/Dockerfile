# Home Assistant Community App v0.32.0 (amd64), including Tailscale 1.106.5.
FROM ghcr.io/hassio-addons/tailscale/amd64@sha256:18940a500b39a4bd363c21c42ec08f1be071ac90853c838fe2934042e02321cc

# Only the forwarding patch differs from the released runtime.
COPY --chmod=0755 rootfs/usr/bin/setup-forwarding-to-host rootfs/usr/bin/remove-forwarding-to-host /usr/bin/
COPY --chmod=0755 rootfs/etc/s6-overlay/scripts/stage2_hook.sh /etc/s6-overlay/scripts/
COPY --chmod=0755 rootfs/etc/s6-overlay/s6-rc.d/forwarding/run /etc/s6-overlay/s6-rc.d/forwarding/

ARG BUILD_VERSION=0.32.0-1
LABEL io.hass.name="Tailscale (eahmann Serve fix)" \
      io.hass.description="Unofficial fork with local HTTPS access to Tailscale Serve" \
      io.hass.version="${BUILD_VERSION}" \
      maintainer="eahmann" \
      org.opencontainers.image.title="Tailscale (eahmann Serve fix)" \
      org.opencontainers.image.description="Unofficial fork with local HTTPS access to Tailscale Serve" \
      org.opencontainers.image.vendor="eahmann" \
      org.opencontainers.image.version="${BUILD_VERSION}" \
      org.opencontainers.image.revision="a6646ad12fb310dccbfcb0f433585b14e4f57163" \
      org.opencontainers.image.source="https://github.com/eahmann/app-tailscale" \
      org.opencontainers.image.url="https://github.com/eahmann/app-tailscale/tree/haos" \
      org.opencontainers.image.documentation="https://github.com/eahmann/app-tailscale/blob/haos/README.md"
