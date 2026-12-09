import json
import socket
import sys
import uuid
from urllib.request import ProxyHandler, Request, build_opener


HOST = "aks-cilium-orders-api"
PORT = 8080
BASE = f"http://{HOST}:{PORT}"


def allowed():
    opener = build_opener(ProxyHandler({}))

    def check(path, expected, method="GET"):
        with opener.open(Request(BASE + path, method=method), timeout=10) as response:
            actual = json.load(response)
        if actual != expected:
            raise RuntimeError(f"{method} {path}: expected {expected}, got {actual}")

    check("/orders", {"count": 3, "digest": "8fb16c39faf6e3b2b3ab00c1af2c0798"})
    token = str(uuid.uuid4())
    check(f"/orders/validation/{token}", {"status": "validated"}, "POST")
    check("/orders/validation", {"token": token})
    print("Allowed client verified the three seed orders and read back its new write.")


def denied():
    # Resolve outside the exception handler: DNS failure is not a policy drop.
    addresses = set(socket.getaddrinfo(HOST, PORT, type=socket.SOCK_STREAM))
    if not addresses:
        raise RuntimeError(f"DNS returned no addresses for {HOST}")
    print(f"Denied client resolved {HOST} to {', '.join(sorted({a[4][0] for a in addresses}))}.", flush=True)
    for _ in range(3):
        for family, kind, protocol, _, address in addresses:
            with socket.socket(family, kind, protocol) as connection:
                connection.settimeout(3)
                try:
                    connection.connect(address)
                except (socket.timeout, TimeoutError):
                    continue
                raise RuntimeError(f"Denied client connected to {address}")
    print(f"Denied client timed out on all three TCP attempts per address to {HOST}:{PORT}.")


if __name__ == "__main__":
    {"allowed": allowed, "denied": denied}[sys.argv[1]]()
