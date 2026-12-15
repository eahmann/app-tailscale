"""Run with unshare -Ur python3 tests/forwarding.py on Linux (Python 3.12+).

Requires iproute2, iptables-nft, OpenSSL and util-linux. Each test creates a
fresh network namespace. Only Supervisor, bashio and node discovery are faked.
"""

import http.client
import os
from pathlib import Path
import select
import socket
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest


ROOT = Path(__file__).resolve().parents[1] / "tailscale/rootfs"
NODE = ("100.64.0.1", "fd7a:115c:a1e0::1")
HOST = ("192.0.2.1", "2001:db8::1")
OTHER = ("100.64.0.2", "fd7a:115c:a1e0::2")
TABLES = ("iptables-nft", "ip6tables-nft")

STUBS = """
set -euo pipefail
LOG_FD=2
bashio::api.supervisor() { true; }
bashio::var.false() { [[ "$1" == false ]]; }
bashio::var.has_value() { [[ -n "$1" ]]; }
bashio::var.is_empty() { [[ -z "$1" ]]; }
bashio::var.equals() { [[ "$1" == "$2" ]]; }
bashio::config() { echo "${!1}"; }
bashio::config.true() { [[ "${!1}" == true ]]; }
bashio::config.equals() { [[ "${!1}" == "$2" ]]; }
bashio::network.ipv4_method() { echo static; }
bashio::network.ipv6_method() { echo static; }
bashio::network.ipv4_address() { echo "$lan4"; }
bashio::network.ipv6_address() { echo "$lan6"; }
ipcalc() { echo "$2"; }
bashio::jq() { echo "$1"; }
bashio::log.info() { :; }
bashio::log.notice() { :; }
bashio::log.warning() { echo "$*" >&2; }
log-error-with-banner() { echo "$*" >&2; exit 1; }
iptables() { iptables-nft "$@"; }
ip6tables() { ip6tables-nft "$@"; }
tailscale() { if [[ "$2" == -4 ]]; then echo "$ts4"; else echo "$ts6"; fi; }
"""


def run(*args, **kwargs):
    return subprocess.check_output(args, text=True, timeout=10, **kwargs).strip()


def listener(address, port, kind=socket.SOCK_STREAM):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    sock = socket.socket(family, kind)
    sock.settimeout(2)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if address in NODE:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, b"tailscale0")
    sock.bind((address, port))
    if kind == socket.SOCK_STREAM:
        sock.listen()
    return sock


class Forwarding(unittest.TestCase):
    def setUp(self):
        os.unshare(os.CLONE_NEWNET)  # Never modify networking in the caller's namespace.
        run("ip", "link", "set", "lo", "up")
        run("ip", "link", "add", "tailscale0", "type", "veth", "peer", "name", "peer0")
        for dev in ("peer0", "tailscale0"):
            run("ip", "link", "set", dev, "up")
        for node, host, other in zip(NODE, HOST, OTHER):
            for address, dev in [(node, "tailscale0"), (host, "lo"), (other, "lo")]:
                run("ip", "addr", "add", address, "dev", dev, *(["nodad"] if ":" in address else []))
        for setting in ("ipv4/ip_forward", "ipv6/conf/all/forwarding"):
            Path("/proc/sys/net", setting).write_text("1")

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.config = dict(
            share_homeassistant="serve",
            share_on_port="443",
            ts4=NODE[0],
            ts6=NODE[1],
            lan4=HOST[0],
            lan6=HOST[1],
        )
        for action in ("setup", "remove"):
            name = action + "-forwarding-to-host"
            code = (ROOT / "usr/bin" / name).read_text()
            script = self.path / name
            script.write_text(
                "#!/bin/bash\n"
                + STUBS
                + code.replace("/opt/tailscale ", "tailscale ").replace("/run/", tmp.name + "/")
            )
            script.chmod(0o700)

    def environment(self):
        return dict(os.environ, **self.config, PATH=f"{self.path}:{os.environ['PATH']}")

    def helper(self, action, *args):
        return run(action + "-forwarding-to-host", *args, env=self.environment())

    def rules(self):
        return [run(cmd, "-t", "nat", "-S") for cmd in TABLES]

    def check_tcp(self, address, port, target):
        with listener(target, port) as server:
            with socket.create_connection((address, port), 2) as client:
                with server.accept()[0] as conn:
                    conn.sendall(b"ok")
                    self.assertEqual(client.recv(2), b"ok")

    def check_udp(self, address, port, target):
        with listener(target, port, socket.SOCK_DGRAM) as server:
            with socket.socket(server.family, socket.SOCK_DGRAM) as client:
                client.sendto(b"ok", (address, port))
                self.assertEqual(server.recv(2), b"ok")

    def test_verified_https(self):
        cert, key = self.path / "cert", self.path / "key"
        run(
            "openssl",
            "req",
            "-x509",
            "-nodes",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-days",
            "1",
            "-subj",
            "/CN=node.example",
            "-addext",
            "subjectAltName=DNS:node.example",
            "-keyout",
            key,
            "-out",
            cert,
            stderr=subprocess.DEVNULL,
        )
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(cert, key)
        trust = ssl.create_default_context(cafile=cert)

        def serve(server):
            with tls.wrap_socket(server.accept()[0], server_side=True) as conn:
                conn.recv(4096)
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nServe")

        self.helper("setup")
        for address in NODE:
            with self.subTest(address=address), listener(address, 443) as server:
                with socket.create_connection((address, 443), 2) as raw:
                    thread = Thread(target=serve, args=(server,))
                    thread.start()
                    with trust.wrap_socket(raw, server_hostname="node.example") as client:
                        client.sendall(b"GET / HTTP/1.1\r\nHost: node.example\r\n\r\n")
                        response = http.client.HTTPResponse(client)
                        response.begin()
                        self.assertEqual((response.status, response.read()), (200, b"Serve"))
                    thread.join(3)

    def test_ports_and_cleanup(self):
        for cmd in TABLES:
            run(cmd, "-t", "nat", "-A", "OUTPUT", "-p", "tcp", "--dport", "9999", "-j", "RETURN")
        initial = self.rules()
        for mode in ("serve", "funnel", "disabled"):
            for port in (443, 8443, 10000):
                with self.subTest(mode=mode, port=port):
                    self.config.update(share_homeassistant=mode, share_on_port=str(port))
                    self.helper("setup")
                    installed = self.rules()
                    self.helper("setup")
                    self.assertEqual(installed, self.rules())
                    self.assertEqual(self.helper("setup", "test"), self.helper("remove", "test"))
                    for node, host, other in zip(NODE, HOST, OTHER):
                        self.check_tcp(node, port, host if mode == "disabled" else node)
                        self.check_tcp(node, 443 if port != 443 else 8443, host)
                        self.check_tcp(node, 53, host)
                        self.check_udp(node, 53, host)
                        self.check_udp(node, port, host)
                        self.check_tcp(other, port, other)
                    self.helper("remove")
                    self.helper("remove")
                    self.assertEqual(self.rules(), initial)

    def test_other_nat_rules(self):
        # An independent redirect at the same address must survive shutdown.
        for cmd, node, other in zip(TABLES, NODE, OTHER):
            run(
                cmd,
                "-t",
                "nat",
                "-A",
                "OUTPUT",
                "-d",
                node,
                "-p",
                "udp",
                "--dport",
                "123",
                "-j",
                "DNAT",
                "--to-destination",
                other,
            )
        before = self.rules()
        self.helper("setup")
        for node, other in zip(NODE, OTHER):
            self.check_udp(node, 123, other)
        self.helper("remove")
        self.assertEqual(self.rules(), before)

    def test_firewall(self):
        self.helper("setup")
        for cmd, node in zip(TABLES, NODE):
            self.check_tcp(node, 443, node)
            run(cmd, "-A", "OUTPUT", "-p", "tcp", "-d", node, "--dport", "443", "-j", "DROP")
            with listener(node, 443), self.assertRaises(TimeoutError):
                socket.create_connection((node, 443), 0.2)

    def test_network_changes(self):
        initial = self.rules()
        self.helper("setup")
        for change in (
            dict(lan4="192.0.2.10"),
            dict(share_on_port="8443"),
            dict(ts4=OTHER[0], ts6=OTHER[1]),
            dict(lan4="", lan6=HOST[1]),
            dict(lan4=HOST[0], lan6=""),
            dict(share_homeassistant="disabled"),
            dict(lan4="", lan6=""),
        ):
            self.config.update(change)
            self.assertNotEqual(self.helper("setup", "test"), self.helper("remove", "test"))
            self.helper("remove")
            self.assertEqual(self.rules(), initial)
            self.helper("setup")
            self.assertEqual(self.helper("setup", "test"), self.helper("remove", "test"))
            if self.config["ts4"] == OTHER[0]:
                self.check_tcp(NODE[0], 53, NODE[0])
            if not self.config["lan4"]:
                self.assertEqual(self.rules()[0], initial[0])
            if not self.config["lan6"]:
                self.assertEqual(self.rules()[1], initial[1])
        self.assertEqual(self.rules(), initial)

    def test_incoming(self):
        # Raw peer traffic that reaches the kernel still uses PREROUTING.
        self.helper("setup")
        with subprocess.Popen(
            ["unshare", "-n", "sh", "-c", "echo ready; exec cat"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as peer:
            try:
                self.assertEqual(peer.stdout.readline(), b"ready\n")
                run("ip", "link", "set", "peer0", "netns", str(peer.pid))
                enter = ["nsenter", "-n", "-t", str(peer.pid)]
                run(*enter, "ip", "link", "set", "peer0", "up")
                for node, host, remote in zip(NODE, HOST, ("100.64.0.3", "fd7a:115c:a1e0::3")):
                    run(
                        *enter,
                        "ip",
                        "addr",
                        "add",
                        remote,
                        "dev",
                        "peer0",
                        *(["nodad"] if ":" in remote else []),
                    )
                    run(*enter, "ip", "route", "add", node, "dev", "peer0")
                    run("ip", "route", "add", remote, "dev", "tailscale0")
                    with listener(host, 443) as server:
                        run(
                            *enter,
                            sys.executable,
                            "-c",
                            "import socket,sys; socket.create_connection((sys.argv[1],443),2).close()",
                            node,
                        )
                        server.accept()[0].close()
            finally:
                peer.terminate()

    def stage2(self, userspace):
        # Run only the stage 2 forwarding block, with a private bundle directory.
        hook = (ROOT / "etc/s6-overlay/scripts/stage2_hook.sh").read_text()
        start = hook.index("\nfi", hook.index("# Disable protect-subnets")) + 3
        gate = hook[start : hook.index("# Disable mss-clamping")]
        service = self.path / "forwarding"
        service.touch()
        code = (
            STUBS
            + """
rm() {
    [[ "$1" == /etc/s6-overlay/user-bundles.d/user/contents.d/forwarding ]]
    command rm "$TEST_SERVICE"
}
"""
            + gate
        )
        run(
            "bash",
            "-c",
            code,
            env=dict(self.environment(), userspace_networking=userspace, TEST_SERVICE=str(service)),
        )
        self.assertEqual(service.exists(), userspace == "false")

    def test_service_restart(self):
        initial = self.rules()
        fifo = self.path / "nm-dispatcher-monitor-fifodir"
        fifo.mkdir()
        results = self.path / "s6-linux-init-container-results"
        results.mkdir()
        (results / "exitcode").write_text("0")

        def service(script):
            body = (ROOT / "etc/s6-overlay/s6-rc.d/forwarding" / script).read_text()
            return STUBS + body.replace("/run/", f"{self.path}/")

        for port in (443, 8443):
            self.config.update(share_on_port=str(port))
            self.stage2("false")
            with subprocess.Popen(
                ["bash", "-c", "exec 3>&1\n" + service("run")],
                env=self.environment(),
                stdout=subprocess.PIPE,
            ) as process:
                try:
                    self.assertTrue(select.select([process.stdout], [], [], 5)[0])
                    self.assertEqual(process.stdout.readline(), b"\n")
                    for node in NODE:
                        self.check_tcp(node, port, node)
                finally:
                    process.terminate()
            run("bash", "-c", service("finish"), "finish", "0", "0", "forwarding", env=self.environment())
            self.assertEqual(self.rules(), initial)
            self.assertFalse((fifo / "forwarding").exists())

    def test_missing_node_family(self):
        initial = self.rules()
        for idx, key in enumerate(("ts4", "ts6")):
            self.config[key] = ""
            self.helper("setup")
            self.assertEqual(self.rules()[idx], initial[idx])
            self.check_tcp(NODE[1 - idx], 443, NODE[1 - idx])
            self.helper("remove")
            self.assertEqual(self.rules(), initial)
            self.config[key] = NODE[idx]

    def test_userspace_gate(self):
        initial = self.rules()
        for mode in ("false", "true"):
            # Simulate an unclean stop, with no finish or cached addresses.
            self.helper("setup")
            self.assertNotEqual(self.rules(), initial)
            self.stage2(mode)
            self.assertEqual(self.rules(), initial)


if __name__ == "__main__":
    unittest.main(verbosity=2)
