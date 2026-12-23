"""
Replay a captured sequence of Modbus/TCP requests against a live
target, over a FRESH TCP connection (not raw packet injection).

This sends requests at the application layer and reads real
responses from the target, which is what actually works against a
live TCP/IP stack (see prior discussion: raw tcpreplay of the
original frames will almost certainly just get RST'd, since the
target's TCP sequence numbers have moved on since capture).

!!! SAFETY !!!
- Only point this at a device you own / are authorized to test.
- This WILL execute Write Single/Multiple Register and Write Single
  Coil requests found in the capture, exactly as captured. If any of
  those correspond to real setpoints/outputs on physical equipment,
  this changes real state. Review requests_summary() output and/or
  the raw JSON BEFORE running with --execute.
- Defaults to DRY RUN. You must pass --execute to actually send
  anything, and --allow-writes to let write function codes through.
"""
import argparse
import json
import sys
import time

from pymodbus.client import ModbusTcpClient
from pymodbus.pdu import ExceptionResponse

READ_FUNCS  = {1, 2, 3, 4}
WRITE_FUNCS = {5, 6, 15, 16, 22, 23}

FUNC_NAMES = {
    1: "Read Coils", 2: "Read Discrete Inputs", 3: "Read Holding Registers",
    4: "Read Input Registers", 5: "Write Single Coil",
    6: "Write Single Register", 15: "Write Multiple Coils",
    16: "Write Multiple Registers",
}


def load_requests(path):
    with open(path) as f:
        return json.load(f)


def requests_summary(reqs):
    print(f"{len(reqs)} requests loaded")
    counts = {}
    for r in reqs:
        counts[r["func"]] = counts.get(r["func"], 0) + 1
    for func, n in sorted(counts.items()):
        kind = "WRITE" if func in WRITE_FUNCS else "read"
        print(f"  func {func:2d} ({FUNC_NAMES.get(func,'?'):28s}) [{kind}] x{n}")


def replay(host, port, reqs, execute, allow_writes, delay, limit, unit_override=None):
    client = ModbusTcpClient(host, port=port)
    if not client.connect():
        print(f"Could not connect to {host}:{port}")
        sys.exit(1)

    sent = skipped = errors = 0
    try:
        for i, r in enumerate(reqs):
            if limit and i >= limit:
                break

            func = r["func"]
            unit = unit_override if unit_override is not None else r["unit_id"]
            pdu_bytes = bytes.fromhex(r["pdu_hex"])

            is_write = func in WRITE_FUNCS
            if is_write and not allow_writes:
                skipped += 1
                continue

            tag = "WRITE" if is_write else "read "
            print(f"[{i}] {tag} func={func} unit={unit} pdu={pdu_bytes.hex()}", end="")

            if not execute:
                print("  (dry run, not sent)")
                continue

            # Low-level: send the exact captured PDU bytes as a custom request
            # over a live, correctly-sequenced TCP session + proper MBAP framing.
            from pymodbus.pdu.pdu import ModbusPDU

            class RawPDU(ModbusPDU):
                function_code = pdu_bytes[0]

                def __init__(self, raw, slave=unit, transaction=0):
                    super().__init__(dev_id=slave, transaction_id=transaction)
                    self.raw = raw

                def encode(self):
                    return self.raw[1:]  # function code is handled separately

                def decode(self, data):
                    self.raw_response = data

            req = RawPDU(pdu_bytes, slave=unit)
            try:
                resp = client.execute(no_response_expected=False, request=req)
                if isinstance(resp, ExceptionResponse):
                    print(f"  -> EXCEPTION {resp}")
                    errors += 1
                else:
                    print(f"  -> ok")
                    sent += 1
            except Exception as e:
                print(f"  -> ERROR {e}")
                errors += 1

            if delay:
                time.sleep(delay)
    finally:
        client.close()

    print(f"\nDone. sent={sent} skipped_writes={skipped} errors={errors}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True, help="target IP, e.g. 192.168.0.2")
    ap.add_argument("--port", type=int, default=502)
    ap.add_argument("--requests", default="modbus_requests.json")
    ap.add_argument("--execute", action="store_true",
                     help="actually send requests (default: dry run / print only)")
    ap.add_argument("--allow-writes", action="store_true",
                     help="also send Write* function codes (default: reads only)")
    ap.add_argument("--delay", type=float, default=0.05,
                     help="seconds between requests")
    ap.add_argument("--limit", type=int, default=0,
                     help="stop after N requests (0 = all)")
    ap.add_argument("--unit", type=int, default=None,
                     help="override unit/slave id for all requests")
    ap.add_argument("--summary-only", action="store_true",
                     help="just print function code breakdown and exit")
    args = ap.parse_args()

    reqs = load_requests(args.requests)
    requests_summary(reqs)

    if args.summary_only:
        return

    if args.allow_writes and not args.execute:
        print("\n(Writes allowed, but --execute not set: dry run, nothing sent)")

    replay(args.host, args.port, reqs,
           execute=args.execute,
           allow_writes=args.allow_writes,
           delay=args.delay,
           limit=args.limit,
           unit_override=args.unit)


if __name__ == "__main__":
    main()
