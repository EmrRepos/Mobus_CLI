"""
Distinguish "this register differs because of role" from "this register
differs because it's live telemetry that changes every second regardless
of who's logged in."

Method: for each candidate address, read it N times in a row (fast,
same role, same session) and report min/max/stddev. A register that's
genuinely role-dependent will be STABLE (same value every read) within
one role's session. A register that's just noisy process data will
visibly vary even within a single role's session -- which tells you
it's not a reliable role indicator, whatever the earlier one-shot diff
showed.

Then do the same for the other role, and only trust an address as a
real role indicator if:
  - it's stable (low/no variance) within EACH role's session, AND
  - the stable value differs BETWEEN roles.
"""
import argparse
import statistics
import time

from pymodbus.client import ModbusTcpClient
from pymodbus.pdu import ExceptionResponse

import sys
sys.path.insert(0, ".")
from modbus_inter import connect_stable, do_login  # reuse existing login logic

# Candidates worth checking, from the earlier diff -- single/small
# registers that looked suspiciously clean rather than noisy.
CANDIDATES = [
    (0x1d13, 1),
    (0x15d1, 1),
    (0x0557, 1),   # the "status" register you poll right after every 0x0556 write
]


def sample(client, unit, addr, count, n, delay):
    vals = []
    for _ in range(n):
        resp = client.read_holding_registers(address=addr, count=count, device_id=unit)
        if resp.isError() or isinstance(resp, ExceptionResponse):
            vals.append(None)
        else:
            vals.append(tuple(resp.registers))
        time.sleep(delay)
    return vals


def summarize(addr, vals):
    clean = [v for v in vals if v is not None]
    unique = set(clean)
    stable = len(unique) <= 1
    print(f"  0x{addr:04x}: samples={vals}")
    print(f"    stable={stable}  unique_values={unique}")
    return unique


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=502)
    ap.add_argument("--unit", type=int, default=1)
    ap.add_argument("--samples", type=int, default=5)
    ap.add_argument("--delay", type=float, default=0.3)
    args = ap.parse_args()

    results = {}
    for role in ("operator", "admin"):
        print(f"\n=== role: {role} ===")
        client = connect_stable(args.host, args.port)
        do_login(client, args.unit, role=role)
        time.sleep(0.5)  # let the device process the login before reading

        results[role] = {}
        for addr, count in CANDIDATES:
            vals = sample(client, args.unit, addr, count, args.samples, args.delay)
            unique = summarize(addr, vals)
            results[role][addr] = unique
        client.close()

    print("\n=== verdict ===")
    for addr, count in CANDIDATES:
        op_vals = results["operator"][addr]
        ad_vals = results["admin"][addr]
        stable_each = len(op_vals) <= 1 and len(ad_vals) <= 1
        differs = op_vals != ad_vals
        if stable_each and differs:
            print(f"  0x{addr:04x}: LIKELY ROLE INDICATOR  "
                  f"(operator={op_vals}, admin={ad_vals})")
        elif not stable_each:
            print(f"  0x{addr:04x}: NOISY within a role -- not a reliable indicator "
                  f"(operator={op_vals}, admin={ad_vals})")
        else:
            print(f"  0x{addr:04x}: stable but SAME across roles -- not role-related "
                  f"(value={op_vals})")


if __name__ == "__main__":
    main()
