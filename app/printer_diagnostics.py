"""Local, read-only setup checks. No credentials are sent by this module."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import math
import socket
import ssl

from app.printer_config import model_profile, read_printer_config, valid_serial


MQTT_PORT = 8883
PRIVATE_LAN_NETWORKS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)
MAX_WORKERS = 8


def _is_private_lan_host(address):
    return (
        any(address in network for network in PRIVATE_LAN_NETWORKS)
        and address.packed[-1] not in (0, 255)
    )


def approved_target(value):
    try:
        address = ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError:
        raise ValueError("Target must be a literal private LAN IPv4 address") from None
    if not _is_private_lan_host(address):
        raise ValueError("Target must be a host address in a private RFC1918 LAN subnet")
    return str(address)


def approved_source(value):
    try:
        address = ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError:
        raise ValueError("Source must be a literal private LAN IPv4 address on this host") from None
    if not _is_private_lan_host(address):
        raise ValueError("Source must be a host address in a private RFC1918 LAN subnet")
    return str(address)


def approved_subnet(value):
    try:
        network = ipaddress.IPv4Network(value, strict=True)
    except ValueError:
        raise ValueError("Discovery requires one exact private /24 subnet (for example 192.168.6.0/24 or 10.42.0.0/24)") from None
    if network.prefixlen != 24 or not any(
        network.subnet_of(private_net) for private_net in PRIVATE_LAN_NETWORKS
    ):
        raise ValueError("Discovery requires one exact private /24 subnet (for example 192.168.6.0/24 or 10.42.0.0/24)")
    return network


def bounded_timeout(value):
    timeout = float(value)
    if not math.isfinite(timeout) or not 0.2 <= timeout <= 5:
        raise ValueError("Timeout must be between 0.2 and 5 seconds")
    return timeout


def inspect_printers(printers):
    """Return issues identified by record position, never by secret input text."""
    issues = []
    seen_ips, seen_serials = {}, {}
    if not printers:
        issues.append((0, "error", "No printers configured. Add records to the private file."))
    for index, printer in enumerate(printers, start=1):
        try:
            ip = approved_target(printer["ip"])
        except ValueError:
            issues.append((index, "error", "IP must be a private RFC1918 LAN IPv4 host address (10.x, 172.16-31.x, or 192.168.x)."))
        else:
            if ip in seen_ips:
                issues.append((index, "error", f"IP duplicates record {seen_ips[ip]}."))
            seen_ips[ip] = index

        serial = (printer.get("serial") or "").strip()
        if not valid_serial(serial):
            issues.append((index, "error", "Serial is missing or invalid for an MQTT device topic."))
        elif serial in seen_serials:
            issues.append((index, "error", f"Serial duplicates record {seen_serials[serial]}."))
        seen_serials[serial] = index
        if serial.upper().startswith("DUMMY") or printer["access_code"].upper().startswith("DUMMY"):
            issues.append((index, "error", "Replace example credentials in the private file."))
        if printer["access_code"] != printer["access_code"].strip():
            issues.append((index, "error", "Access code has surrounding whitespace. Verify it locally."))
        name_key = "".join(char for char in printer["name"].lower() if char.isalnum())
        if name_key == "freddieprintzjr":
            issues.append((index, "error", "Retired hardware must be removed from the private file."))
        if model_profile(printer["model"])[0] == "generic":
            issues.append((index, "warning", model_profile(printer["model"])[1]))
    return issues


def probe(ip, source_ip=None, timeout=2, *, tls=False):
    """Probe one private LAN address on TCP 8883, optionally binding to a local source IP."""
    ip = approved_target(ip)
    bound_source = approved_source(source_ip) if source_ip else None
    timeout = bounded_timeout(timeout)
    stage = "TCP"
    connect_kwargs = {"timeout": timeout}
    if bound_source:
        connect_kwargs["source_address"] = (bound_source, 0)
    try:
        with socket.create_connection((ip, MQTT_PORT), **connect_kwargs) as connection:
            if not tls:
                return "tcp_open", "TCP 8883 is open; this is not proof of a printer."
            stage = "TLS"
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            # Match the service's self-signed LAN TLS policy; this is not identity verification.
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
            with context.wrap_socket(connection, server_hostname=ip):
                return "tls_ok", "TCP and TLS succeeded; MQTT login and reports are not tested."
    except (TimeoutError, socket.timeout):
        return "timeout", f"{stage} timed out. Check power, routing and the TCP 8883 firewall rule."
    except ConnectionRefusedError:
        return "refused", "TCP 8883 was refused. Verify the address and LAN MQTT availability."
    except ssl.SSLError:
        return "tls_failed", "TCP opened but TLS failed. Verify LAN MQTT support and firmware."
    except OSError:
        return "network_error", (
            f"{stage} failed. Verify the source IP belongs to this host, routing and firewall rules."
        )


def discover(subnet, source_ip=None, timeout=2):
    """Scan exactly one private /24 subnet, only on operator invocation."""
    network = approved_subnet(subnet)
    bound_source = approved_source(source_ip) if source_ip else None
    timeout = bounded_timeout(timeout)
    hosts = [str(ip) for ip in network.hosts()]
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as workers:
        results = workers.map(lambda ip: probe(ip, bound_source, timeout), hosts)
        return list(zip(hosts, results))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="Validate the private file without changing it")
    check.add_argument("--config", default="config/printers.json")
    check.add_argument("--probe", action="store_true", help="Also test TCP/TLS, never MQTT login")
    check.add_argument("--printer-id", type=int, help="Probe only this configured printer")
    scan = commands.add_parser("discover", help="Find TCP 8883 candidates, not printer identities")
    scan.add_argument("--subnet", required=True, help="Exact private /24 subnet (e.g. 192.168.6.0/24 or 10.42.0.0/24)")
    for command in (check, scan):
        command.add_argument("--source-ip", help="Optional local private LAN IP to bind outbound probes")
        command.add_argument("--timeout", type=float, default=2, help="Per-stage timeout, 0.2-5 seconds")
    args = parser.parse_args(argv)
    try:
        timeout = bounded_timeout(args.timeout)
        source_ip = approved_source(args.source_ip) if args.source_ip else None
        if args.command == "discover":
            approved_subnet(args.subnet)
            print("Explicit TCP-only discovery; no credentials, TLS, MQTT or configuration changes.")
            results = discover(args.subnet, source_ip, timeout)
            candidates = [ip for ip, (code, _) in results if code == "tcp_open"]
            for ip in candidates:
                print(f"Candidate {ip}: TCP 8883 open; verify model and identity locally.")
            errors = sum(code == "network_error" for _, (code, _) in results)
            timed_out = sum(code == "timeout" for _, (code, _) in results)
            refused = sum(code == "refused" for _, (code, _) in results)
            print(f"Checked {len(results)} hosts; {len(candidates)} candidates; {errors} network errors.")
            print(f"No connection: {refused} refused; {timed_out} timed out.")
            if errors:
                print("Check source binding and routing; discovery was incomplete.")
            print("No response does not prove absence. Discovery cannot cross other networks.")
            return 1 if errors else 0

        if args.printer_id is not None and not args.probe:
            raise ValueError("--printer-id requires --probe; offline checks always validate the whole file")
        printers = read_printer_config(args.config)
        issues = inspect_printers(printers)
        for index, severity, message in issues:
            print(f"{severity.upper()} record {index}: {message}")
        for index, printer in enumerate(printers, start=1):
            print(f"Record {index}: {model_profile(printer['model'])[1]}")
        has_errors = any(severity == "error" for _, severity, _ in issues)
        print(f"Checked {len(printers)} records; {'fix errors before use' if has_errors else 'configuration checks passed'}.")
        if has_errors:
            return 1
        if not args.probe:
            print("Offline check only; no network traffic was sent.")
            return 0
        selected = [p for p in printers if args.printer_id is None or p["id"] == args.printer_id]
        if not selected:
            raise ValueError("No configured printer matches --printer-id")
        failures = 0
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as workers:
            results = workers.map(lambda p: probe(p["ip"], source_ip, timeout, tls=True), selected)
            for printer, (code, detail) in zip(selected, results):
                print(f"Printer {printer['id']}: {code}: {detail}")
                failures += code != "tls_ok"
        print("TLS certificates are not verified, matching the service. Check passive dashboard diagnostics for MQTT login/report state.")
        return 1 if failures else 0
    except (OSError, ValueError) as error:
        # OSError may contain private paths; never render exception messages from I/O.
        print(f"ERROR: {str(error) if isinstance(error, ValueError) else 'Cannot read the private configuration file.'}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
