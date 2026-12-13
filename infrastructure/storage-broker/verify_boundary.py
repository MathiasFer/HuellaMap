"""Refuse to start if the request-serving cgroup can reach EC2 IMDS."""

import os
import socket

if os.geteuid() == 0:
    raise SystemExit("Storage broker sandbox is running as root")
try:
    with socket.create_connection(("169.254.169.254", 80), timeout=2):
        raise SystemExit("Storage broker sandbox can reach IMDS")
except OSError:
    print("Non-root storage broker cannot connect to IMDS.", flush=True)
