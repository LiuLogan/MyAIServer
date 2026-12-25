"""Preflight for the one supported public mapping. Never print raw Serve config."""

import http.client
import json
import re
import sys


def classify(config, dns, target):
    """Only touch the dedicated root proxy on 443. Other ports are independent."""
    if config is None:
        return "absent"
    if not isinstance(config, dict):
        raise ValueError("invalid Serve configuration")
    host = dns + ":443"
    for child in config.get("Foreground", {}).values():
        if classify(child, dns, target) != "absent":
            return "conflict"
    tcp = config.get("TCP", {})
    web = {k: v for k, v in config.get("Web", {}).items() if k.endswith(":443")}
    allow = {k: v for k, v in config.get("AllowFunnel", {}).items() if k.endswith(":443")}
    if "443" not in tcp and not web and not allow:
        return "absent"
    if (tcp.get("443") == {"HTTPS": True} and allow == {host: True}
            and web == {host: {"Handlers": {"/": {"Proxy": target}}}}):
        return "ours"
    return "conflict"


def request(port, host, path, status):
    # Bypass both env proxies and redirects. Never carry auth headers or cookies.
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET", path, headers={"Host": host, "Accept": "application/json"})
        response = conn.getresponse()
        if response.status != status:
            raise ValueError("unexpected response")
        return response.read(1024)
    finally:
        conn.close()


def check(port, dns):
    health = json.loads(request(port, dns, "/__owu_remote/healthz", 200))
    if (health.get("ok") is not True or health.get("configured") is not True
            or health.get("service") != "owu-remote-gateway"):
        raise ValueError("unexpected gateway")
    request(port, dns, "/api/config", 401)
    request(port, dns, "/siwc/admin", 404)


def main():
    mode, dns, listen = sys.argv[1:]
    if not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,62}\.){2,}ts\.net", dns):
        raise ValueError("invalid Tailscale DNS name")
    if not re.fullmatch(r"127\.0\.0\.1:[1-9]\d{0,4}", listen):
        raise ValueError("invalid listener")
    port = int(listen.split(":")[1])
    if port > 65535 or port == 18080:
        raise ValueError("invalid port")
    if mode == "routes":
        print(classify(json.load(sys.stdin), dns, "http://" + listen))
    elif mode == "check":
        check(port, dns)
    else:
        raise ValueError("unknown mode")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, AttributeError, OSError, http.client.HTTPException):
        sys.exit("无法核实网关或 Tailscale 映射，未确认开放。")
