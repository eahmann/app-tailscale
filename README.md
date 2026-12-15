# Tailscale (eahmann Serve fix)

Unofficial amd64 Home Assistant app **0.32.0-1**. Based on the
[community app v0.32.0](https://github.com/hassio-addons/app-tailscale/releases/tag/v0.32.0)
with Tailscale 1.106.5. The [forwarding change](https://github.com/eahmann/app-tailscale/tree/fix/kernel-serve-output)
lets local clients use the node's own Serve HTTPS listener in kernel mode.
The fork adds no proxy, public access, credentials or configuration options.
The app has extensive host access. Review this branch and the pinned image
before installation. Independent HAOS restart and reboot validation is pending.

## Prepare for a separate installation

1. Verify **amd64** in HA system information. Use a working LAN management
   session and keep VM console access. Take an encrypted HA backup including
   the original app, save it off-host and retain the recovery key. Record
   the original version, options, UDP port, toggles and node settings privately.
2. Leave the community app installed. Turn off **Start on boot**, **Watchdog**
   and automatic updates there, then **Stop** it. Verify it stays stopped.
   Never run both apps, including during recovery or backup restoration.
   If a temporary rule or an unclean stop could leave old forwarding behind,
   perform a clean VM reboot with both apps stopped before the baseline.
   The fork deliberately leaves unmarked rules alone.
3. Plan for a new device. The repository and slug give each app its own
   Supervisor data directory. The existing node's identity lives in the
   original app's private `/data/tailscaled.state` and `/data/state`.
   Stopping it preserves that installation for rollback. Copying options
   does not transfer the state, certificate cache or approvals. Avoid copying
   private keys or editing Supervisor storage. There is no automatic cross-app
   identity migration. If the exact node ID/IP must remain, keep the original
   installation and wait for an in-place upstream upgrade.

## Install from the HA app store

1. Go to **Settings → Apps → Install app** (App store). Open **⋮ → Repositories**,
   paste the entire following URL including the branch suffix, select **Add**
   and close the dialog. Refresh the store if necessary.

   ```text
   https://github.com/eahmann/app-tailscale#haos
   ```

2. In **Tailscale Serve fixes by eahmann** select **Tailscale (eahmann Serve fix)**,
   version **0.32.0-1**, and **Install**. The expected ID for that exact URL is
   `06c2f28e_tailscale_serve`. Stop if the name or version differs. Supervisor
   builds the Dockerfile locally. Internet access to GitHub and GHCR is required.
   Leave automatic updates off until you review each patch.
3. Under **Configuration**, retain the [current options](tailscale/DOCS.md)
   and network port settings from your working deployment. Use the new
   defaults for missing fields. From 0.30.6 move top-level `always_use_derp`
   to `tweaks.always_use_derp` and leave `tweaks.force_noise_443` false unless
   already needed. Keep the same login server, policy, routes and DNS settings.
   Set these three fields for private HTTPS, using your existing sharing port
   (443, 8443 or 10000). Save.

   ```yaml
   userspace_networking: false
   share_homeassistant: serve
   share_on_port: 443
   ```

4. Keep existing HA proxy and TLS settings. This assumes remote Serve already
   worked, with MagicDNS and HTTPS certificates enabled for the tailnet. Enable
   **Start on boot** for the fork, select **Start**, then **Open Web UI** and
   complete Tailscale sign-in. Check the app log for startup errors. Use the
   admin console to approve the new device if required. Check ownership, tags,
   route approvals, grants, device posture, key expiry and any IP-based policy.
   Retain the same restrictions. Watch for duplicate route advertisements.
5. Check the assigned MagicDNS name. The app requests the HA hostname and a
   collision can add a suffix. If clients require the original HTTPS origin,
   use the Tailscale admin console's **Machines → … → Edit machine name** to
   reserve a temporary rollback name for the stopped original, then assign the
   old name to the new node if permitted. Record both names. Verify the full
   name, DNS answers and policy before use. Renaming does not transfer identity.
   Allow Serve to obtain a valid certificate for the selected name. Keep the
   original client origin and port if devices have saved data tied to them.
6. From a trusted HAOS host shell with Docker access, optionally verify the
   running fork. Expect `0.32.0-1 a6646ad12fb310dccbfcb0f433585b14e4f57163`.
   The revision identifies the forwarding source. The local image ID can
   vary with Supervisor labels and build time.

   ```sh
   app=$(docker ps --format '{{.Names}}' | grep -E '^(app|addon)_06c2f28e_tailscale_serve$')
   docker inspect --format '{{index .Config.Labels "io.hass.version"}} {{index .Config.Labels "org.opencontainers.image.revision"}}' "$app"
   ```

7. Verify a fresh, certificate-checked HTTPS request from inside HA Core to the
   full `https://<node>.<tailnet>.ts.net[:port]/` and normal access from an
   authorized remote tailnet device. Repeat after a fork restart and after a
   full VM reboot. Make no changes between each restart and its checks.
   A working browser on another device cannot prove local reachability.

## Roll back or return to upstream

Use LAN access. Disable the fork's **Start on boot** and **Watchdog**, stop
it, and confirm it stays stopped. Reverse any DNS name swap with the new
node renamed first. Check original device approval, expiry and routes.
For rollback start the retained community app with its original settings.
For a permanent return, first update that app to a release containing the
fix. Restore its toggles and repeat the HTTPS, remote and restart checks.
The older unpatched version can reproduce the defect.

If original data is missing, restore the trusted backup of the original app
to its own installation with the fork stopped. Reauthentication may be
necessary. Only retire the unused device, app and repository after verifying
the active one. Verify node IDs before removing anything in the admin console.

## Build and verify

The app manifest omits `image`. The Dockerfile uses the released amd64 image
by immutable digest as a base and copies all four changed runtime files over
it. No dependency downloads happen inside the build. The tag fixes the source.
For a build with normalized source times use recent Git and Docker Buildx.
Build from a directory so BuildKit applies the four-file allowlist in
`tailscale/.dockerignore`. A streamed tar context can skip that filter.

```bash
git clone --branch haos-0.32.0-1 https://github.com/eahmann/app-tailscale.git
cd app-tailscale
git fetch https://github.com/hassio-addons/app-tailscale.git tag v0.32.0
epoch=$(git log -1 --format=%ct)
context=$(mktemp -d)
git archive --format=tar --mtime="@$epoch" HEAD:tailscale | tar -xf - -C "$context"
docker buildx build --load --platform linux/amd64 --provenance=false \
    --build-arg SOURCE_DATE_EPOCH="$epoch" --build-arg BUILD_VERSION=0.32.0-1 \
    --tag local/tailscale-serve:0.32.0-1 "$context"
tests/check-image.sh local/tailscale-serve:0.32.0-1
unshare -Ur python3 tests/forwarding.py
```

The last command needs Linux, Python 3.12+, unprivileged user namespaces,
iproute2, iptables-nft, OpenSSL and util-linux. The tests use veth peers and
a TLS listener in isolated namespaces. The image check uses a disposable
container without external networking and with NET_ADMIN. Neither test
registers a Tailscale device or contacts a live Home Assistant.

## Maintain this fork

- Keep the packaging branch separate from upstream contributions. Monitor
  [releases](https://github.com/hassio-addons/app-tailscale/releases) and
  Tailscale security updates. Pinned images never update automatically.
- Fetch the next upstream release and inspect its forwarding, service selection
  and config changes. Run the regression suite against it first. If fixed,
  validate an upstream installation and retire the fork.
- Otherwise create a fresh patch branch at that release, port the tests and
  the forwarding change, and merge the reviewed result into a candidate based
  on `haos`. Resolve packaging conflicts in favor of the new upstream options,
  AppArmor policy and service layout while retaining the fork name, slug,
  repository URL and amd64 restriction.
- Update the Dockerfile base digest from the new published amd64 image and
  revision from the new patch branch. Compare the changed rootfs paths with
  the .dockerignore allowlist. Bump the version in the manifest, Dockerfile
  and guide, update the changelog and repeat the lint, build, image and HAOS checks. Tag the
  tested commit and fast-forward `haos`. Never reuse an existing version.
  If no upstream image exists, wait for it or use a reviewed full source build.
- Do not publish a fork GitHub Release with the inherited upstream deployment
  workflow. This installation uses the branch and Git tags only.

Original app by [Home Assistant Community Apps](https://github.com/hassio-addons/app-tailscale).
[MIT license](LICENSE.md).
