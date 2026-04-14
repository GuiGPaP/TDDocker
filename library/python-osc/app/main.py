"""Minimal OSC server — receives OSC and sends periodic heartbeat to TD.

Env vars:
    OSC_SEND_PORT: UDP port to send OSC to TD (default 7000)
    OSC_RECV_PORT: UDP port to receive OSC from TD (default 7001)
    TD_HOST: TouchDesigner host address (default host.docker.internal)
"""

import os
import time
import threading

from pythonosc import osc_server, dispatcher, udp_client

SEND_PORT = int(os.environ.get("OSC_SEND_PORT", "7000"))
RECV_PORT = int(os.environ.get("OSC_RECV_PORT", "7001"))
TD_HOST = os.environ.get("TD_HOST", "host.docker.internal")


def handle_message(address, *args):
    """Print any received OSC message."""
    print(f"Received: {address} {args}")


def heartbeat_loop(client):
    """Send /heartbeat with a timestamp every 2 seconds."""
    while True:
        client.send_message("/heartbeat", time.time())
        time.sleep(2)


def main():
    # OSC client → sends to TouchDesigner
    client = udp_client.SimpleUDPClient(TD_HOST, SEND_PORT)

    # OSC server → receives from TouchDesigner
    disp = dispatcher.Dispatcher()
    disp.set_default_handler(handle_message)
    server = osc_server.ThreadingOSCUDPServer(("0.0.0.0", RECV_PORT), disp)

    # Start heartbeat in background
    threading.Thread(target=heartbeat_loop, args=(client,), daemon=True).start()

    print(f"OSC server listening on :{RECV_PORT}, sending to {TD_HOST}:{SEND_PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
