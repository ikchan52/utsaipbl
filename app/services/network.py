import ipaddress
import socket


def _detect_primary_ip() -> str | None:
    for probe in ("8.8.8.8", "192.168.1.1", "10.255.255.255"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(0.3)
                sock.connect((probe, 80))
                ip = sock.getsockname()[0]
            addr = ipaddress.IPv4Address(ip)
            if not addr.is_loopback and not addr.is_unspecified:
                return ip
        except OSError:
            continue
    return None


def _classify_ipv4(ip: str) -> tuple[str, int]:
    addr = ipaddress.IPv4Address(ip)
    if addr.is_link_local:
        return "Link-Local", 2
    if addr.is_private:
        return "LAN", 0
    return "Lainnya", 1


def _normalize_cftunnel_base_url(raw_url: str | None) -> str:
    clean = str(raw_url or "").strip().rstrip("/")
    if clean.lower().endswith("/upload"):
        clean = clean[:-7].rstrip("/")
    return clean


def detect_network_info(
    port: int,
    browser_host: str | None,
    cftunnel_base_url: str = "",
) -> dict:
    hostname = socket.gethostname()
    primary_ip = _detect_primary_ip()

    raw_ips: set[str] = set()
    if primary_ip:
        raw_ips.add(primary_ip)

    try:
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            candidate = info[4][0]
            try:
                addr = ipaddress.IPv4Address(candidate)
            except ipaddress.AddressValueError:
                continue
            if not addr.is_loopback and not addr.is_unspecified:
                raw_ips.add(candidate)
    except OSError:
        pass

    sorted_ips = sorted(
        raw_ips,
        key=lambda ip: (
            0 if ip == primary_ip else 1,
            _classify_ipv4(ip)[1],
            ip,
        ),
    )

    if not primary_ip and sorted_ips:
        primary_ip = sorted_ips[0]

    addresses = [
        {
            "ip": ip,
            "scope": _classify_ipv4(ip)[0],
            "is_primary": ip == primary_ip,
            "upload_url": f"http://{ip}:{port}/upload",
        }
        for ip in sorted_ips
    ]

    upload_url = f"http://{primary_ip}:{port}/upload" if primary_ip else None
    esp_snippet = f'String serverName = "{upload_url}";' if upload_url else None

    clean_cftunnel = _normalize_cftunnel_base_url(cftunnel_base_url)
    cftunnel_upload_url = f"{clean_cftunnel}/upload" if clean_cftunnel else None
    cftunnel_esp_snippet = (
        f'String serverName = "{cftunnel_upload_url}";' if cftunnel_upload_url else None
    )

    return {
        "hostname": hostname,
        "browser_host": browser_host,
        "port": port,
        "primary_ip": primary_ip,
        "upload_url": upload_url,
        "esp_snippet": esp_snippet,
        "cftunnel_base_url": clean_cftunnel or None,
        "cftunnel_upload_url": cftunnel_upload_url,
        "cftunnel_esp_snippet": cftunnel_esp_snippet,
        "addresses": addresses,
    }
