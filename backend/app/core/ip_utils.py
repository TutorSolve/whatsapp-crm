import ipaddress
from werkzeug.middleware.proxy_fix import ProxyFix


class TrustedProxyMiddleware:
    """Apply forwarding headers only when the immediate peer is a configured proxy."""

    def __init__(self, app, networks: str, hops: int):
        self.app = app
        self.proxy_app = ProxyFix(app, x_for=hops, x_proto=hops)
        self.networks = [ipaddress.ip_network(network.strip()) for network in networks.split(",")]

    def __call__(self, environ, start_response):
        try:
            peer = ipaddress.ip_address(normalize_ip(environ.get("REMOTE_ADDR")))
        except ValueError:
            return self.app(environ, start_response)

        if any(peer in network for network in self.networks):
            return self.proxy_app(environ, start_response)
        return self.app(environ, start_response)


def normalize_ip(raw_ip: str | None) -> str:
    """Return canonical IPv4/IPv6 string, unwrapping IPv4-mapped IPv6 addresses."""
    text = (raw_ip or "").strip()
    if not text:
        return "unknown"
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return text
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return str(addr)


def ip_match_key(raw_ip: str | None) -> str:
    """
    Derive stable IP identity key for login trust & OTP verification.
    - IPv4 uses exact /32 host identity.
    - Routable IPv6 uses /64 prefix so carrier/Wi-Fi RFC 8981 privacy address
      rotation within the same network does not trigger false OTP lockouts.
    """
    canonical = normalize_ip(raw_ip)
    if canonical == "unknown":
        return canonical
    try:
        addr = ipaddress.ip_address(canonical)
    except ValueError:
        return canonical
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.is_loopback or addr.is_unspecified or addr.is_link_local:
            return str(addr)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def is_same_ip_identity(ip_a: str | None, ip_b: str | None) -> bool:
    """Compare two client IPs using stable host/IPv6-/64 identity."""
    key_a = ip_match_key(ip_a)
    key_b = ip_match_key(ip_b)
    if key_a == "unknown" or key_b == "unknown":
        return False
    return key_a == key_b
