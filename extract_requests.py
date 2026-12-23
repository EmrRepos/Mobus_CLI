"""
Extract the ordered sequence of Modbus/TCP requests from one TCP flow
in a pcap, and save them as a simple JSON list for replay.

This pulls the REQUESTS ONLY (client -> server:502). It does not try
to reconstruct responses -- a real replay should get live responses
from the target, not replayed canned ones.
"""
import json
import sys
from scapy.all import rdpcap, TCP, Raw

PCAP = "/mnt/user-data/uploads/tcp.pcapng"
OUT  = "/home/claude/modbus_requests.json"

# Which flow to extract. Change these if you want a different session.
SERVER_IP = "192.168.0.2"
SERVER_PORT = 502
CLIENT_PORT = 57395   # the long-lived session we found

def main():
    pkts = rdpcap(PCAP)
    out = []
    for pkt in pkts:
        if TCP not in pkt or Raw not in pkt:
            continue
        if pkt[TCP].dport != SERVER_PORT or pkt[TCP].sport != CLIENT_PORT:
            continue
        data = bytes(pkt[Raw].load)
        if len(data) < 8:
            continue
        proto_id = int.from_bytes(data[2:4], "big")
        if proto_id != 0:
            continue
        unit_id = data[6]
        func    = data[7]
        pdu     = data[7:]   # func code + payload, i.e. what pymodbus needs
        out.append({
            "time": float(pkt.time),
            "unit_id": unit_id,
            "func": func,
            "pdu_hex": pdu.hex(),
        })

    with open(OUT, "w") as f:
        json.dump(out, f, indent=2)

    print(f"Extracted {len(out)} requests from flow "
          f"client:{CLIENT_PORT} -> {SERVER_IP}:{SERVER_PORT}")
    print(f"Wrote {OUT}")

if __name__ == "__main__":
    main()
