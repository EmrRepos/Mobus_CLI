"""
Interactive Modbus/TCP client.

Flow:
  1. Connect to the device over Modbus TCP, verify the link is stable
     (retry a few times before giving up).
  2. Poll every known register/coil address seen in the original
     capture (known_registers.json) and print current values -- this
     is step 3, "read all device data", using THIS device's real
     register map instead of a blind full-range scan.
  3. Drop into an interactive prompt where you issue ad-hoc read or
     write commands by function code + address.

Usage:
  python3 modbus_interactive.py --host 192.168.0.2 [--port 502] [--unit 1]
                                 [--known known_registers.json]

Safety:
  - Reads are always allowed.
  - Writes require typing 'yes' at a confirmation prompt each time,
    unless you pass --no-confirm (use that only once you trust what
    you're doing -- it removes the per-write safety check).
"""
import argparse
import json
import sys
import time

from pymodbus.client import ModbusTcpClient
from pymodbus.pdu import ExceptionResponse

READ_KIND_TO_METHOD = {
    "coils": "read_coils",
    "discrete_inputs": "read_discrete_inputs",
    "holding_registers": "read_holding_registers",
    "input_registers": "read_input_registers",
}

WRITE_HELP = """
Commands:
  connect                        connect to transmitter (no login)
  disconnect                     close TCP connection
  status                         show connection and requested role
  auth                           authentication test status/guidance
  permissions                    display Admin/Operator permission matrix
  session                        session persistence test guidance
  replay                         resend last login on a fresh TCP connection (confirmation)
  login <admin|operator>         send explicit authentication request
  logout                         disconnect and clear local role tracking
  r <kind> <addr> <count>        read, e.g. r holding_registers 0x1d13 1
  w reg <addr> <value>           write single register (confirmation)
  w regs <addr> <v1,v2,...>      write multiple registers (confirmation)
  w coil <addr> <on|off>         write single coil (confirmation)
  rescan                         re-poll known registers
  list                           show known register map
  help                           show this help
  quit                           close connection and exit

<addr> can be hex (0x1d14) or decimal (7444).
<kind>: coils, discrete_inputs, holding_registers, input_registers
Note: TCP disconnect does not verify device-side logout.
"""


LOGINS = {
    "operator": ("operator", "Operator@213#"),
    "admin":    ("admin",    "Admin@213#"),
}


def str_to_regs(s, reg_count):
    b = s.encode("ascii") + b"\x00" * (reg_count * 2)
    b = b[:reg_count * 2]
    return [int.from_bytes(b[i:i+2], "big") for i in range(0, len(b), 2)]


def do_login(client, unit, role="operator"):
    """
    Replay a login handshake observed in the original capture: two
    Write Multiple Registers calls carrying null-padded ASCII strings
    (username, then password) to 0x1d30 / 0x1d29. The capture contains
    two distinct, separately-captured sessions -- 'operator' and
    'admin' -- each a real credential exchange this device's own
    HMI performed and sent in cleartext.

    Many HMI/PLC front-ends gate certain data (commonly live process /
    "input register" values) behind an operator session like this --
    which is the most likely explanation if Read Input Registers
    returns Illegal Data Value (exception code 3) on every address
    while Read Holding Registers works fine.
    """
    if role not in LOGINS:
        print(f"Unknown role '{role}'. Known roles: {list(LOGINS)}")
        return False
    username, password = LOGINS[role]
    print(f"Attempting login replay as '{role}' ({username!r})...")

    user_regs = str_to_regs(username, 7)
    pass_regs = str_to_regs(password, 7)

    r1 = client.write_registers(address=0x1d30, values=user_regs, device_id=unit)
    r2 = client.write_registers(address=0x1d29, values=pass_regs, device_id=unit)

    ok = not (r1.isError() or isinstance(r1, ExceptionResponse)) and \
         not (r2.isError() or isinstance(r2, ExceptionResponse))
    print("Login replay:", "accepted" if ok else "device returned an error/exception")
    return ok


def connect_stable(host, port, retries=5, delay=1.0):
    client = ModbusTcpClient(host, port=port, timeout=3)
    for attempt in range(1, retries + 1):
        print(f"Connecting to {host}:{port} (attempt {attempt}/{retries})...")
        if client.connect():
            # confirm the socket is really usable with a harmless 1-register read
            try:
                test = client.read_holding_registers(address=0, count=1, device_id=1)
                # Even a Modbus exception reply means the TRANSPORT is fine --
                # the device answered. Only a timeout/connection error is bad.
                print("Connected and link is responsive.")
                return client
            except Exception as e:
                print(f"  connected but no response to test read: {e}")
                client.close()
        else:
            print("  connection failed.")
        time.sleep(delay)
    print("Could not establish a stable connection after retries.")
    sys.exit(1)


def parse_addr(s):
    s = s.strip()
    return int(s, 16) if s.lower().startswith("0x") else int(s)


def do_read(client, unit, kind, addr, count):
    method_name = READ_KIND_TO_METHOD.get(kind)
    if method_name is None:
        print(f"Unknown kind '{kind}'. Use one of {list(READ_KIND_TO_METHOD)}")
        return
    method = getattr(client, method_name)
    try:
        resp = method(address=addr, count=count, device_id=unit)
    except Exception as e:
        print(f"  ERROR: {e}")
        return
    if resp.isError() or isinstance(resp, ExceptionResponse):
        print(f"  Modbus exception: {resp}")
        return
    if kind in ("coils", "discrete_inputs"):
        vals = resp.bits[:count]
    else:
        vals = resp.registers
    print(f"  {kind} @0x{addr:04x} x{count} = {vals}")
    return vals


def poll_known(client, unit, known):
    print(f"\n--- Reading all {len(known)} known registers/coils ---")
    for entry in known:
        do_read(client, unit, entry["kind"], entry["address"], entry["count"])
    print("--- Done polling known data ---\n")


def confirm(no_confirm):
    if no_confirm:
        return True
    ans = input("  Confirm write? type 'yes' to proceed: ").strip().lower()
    return ans == "yes"


def do_write(client, unit, args, no_confirm):
    if len(args) < 3:
        print("  Usage: w reg|regs|coil <addr> <value(s)>")
        return
    wtype, addr_s, value_s = args[0], args[1], args[2]
    addr = parse_addr(addr_s)

    if wtype == "reg":
        value = int(value_s, 0)
        print(f"  About to WRITE single register @0x{addr:04x} = {value}")
        if not confirm(no_confirm):
            print("  Cancelled.")
            return
        resp = client.write_register(address=addr, value=value, device_id=unit)
    elif wtype == "regs":
        values = [int(v, 0) for v in value_s.split(",")]
        print(f"  About to WRITE multiple registers @0x{addr:04x} = {values}")
        if not confirm(no_confirm):
            print("  Cancelled.")
            return
        resp = client.write_registers(address=addr, values=values, device_id=unit)
    elif wtype == "coil":
        on = value_s.lower() in ("on", "1", "true", "yes")
        print(f"  About to WRITE single coil @0x{addr:04x} = {on}")
        if not confirm(no_confirm):
            print("  Cancelled.")
            return
        resp = client.write_coil(address=addr, value=on, device_id=unit)
    else:
        print(f"  Unknown write type '{wtype}'")
        return

    if resp.isError() or isinstance(resp, ExceptionResponse):
        print(f"  Modbus exception: {resp}")
    else:
        print("  Write acknowledged by device.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, default=502)
    ap.add_argument("--unit", type=int, default=1)
    ap.add_argument("--known", default="known_registers.json")
    ap.add_argument("--no-confirm", action="store_true",
                     help="skip the per-write 'yes' confirmation (use with care)")
    args = ap.parse_args()

    known = json.load(open(args.known))

    client = connect_stable(args.host, args.port)
    print("Fresh TCP connection; no authentication sent. Use login admin or login operator.")
    requested_role = None
    last_role = None
    connection_open = True

    print(WRITE_HELP)
    try:
        while True:
            try:
                line = input("modbus> ").strip()
            except EOFError:
                break
            if not line:
                continue
            parts = line.split()
            cmd = parts[0].lower()

            if cmd == "connect":
                if connection_open:
                    print("Already connected. Disconnect first for a fresh connection.")
                else:
                    client = ModbusTcpClient(args.host, port=args.port, timeout=3)
                    connection_open = bool(client.connect())
                    requested_role = None
                    print("Connected without authentication." if connection_open else "Connection failed.")
                continue
            elif cmd in ("disconnect", "logout"):
                client.close()
                connection_open = False
                requested_role = None
                print("TCP closed; local role cleared. Device-side logout NOT verified.")
                continue
            elif cmd == "status":
                print(f"TCP: {'connected' if connection_open else 'disconnected'}")
                print(f"Requested role on this connection: {requested_role or 'none'}")
                print("Device-confirmed role: unknown; Modbus write ACK is not authentication proof.")
                continue
            elif cmd == "auth":
                print("AUTH: Connect, test unauthenticated reads, then 'login operator' or 'login admin'.")
                print("Only write ACK is observable; validate authorization with a documented protected operation.")
                print(f"Requested role: {requested_role or 'none'}; confirmed role: unknown")
                continue
            elif cmd == "permissions":
                matrix = [
                    ("Operator functions / totals", "ALLOW", "ALLOW"),
                    ("Enable/disable Wi-Fi", "ALLOW", "DENY"),
                    ("Smart Meter Verification", "ALLOW", "ALLOW"),
                    ("Change SMV schedule / baseline", "ALLOW", "DENY"),
                    ("Modify transmitter configuration", "ALLOW", "DENY"),
                    ("View configuration", "ALLOW", "ALLOW"),
                    ("Download service/historian", "ALLOW", "ALLOW"),
                    ("Change/read protected passwords", "ALLOW", "DENY"),
                ]
                print(f"{'Function':40} {'Admin':8} Operator")
                for name, admin, operator in matrix:
                    print(f"{name:40} {admin:8} {operator}")
                print("Manual validation required: use documented, approved noncritical operations.")
                print("No unknown register is automatically treated as a privileged operation.")
                continue
            elif cmd == "session":
                print(f"TCP: {'connected' if connection_open else 'disconnected'}; requested role: {requested_role or 'none'}")
                print("To test persistence: login admin, disconnect, connect, then compare an approved protected operation.")
                print("0x1d13 values are not verified role identifiers. Disconnect is not server-side logout.")
                continue
            elif cmd == "replay":
                if not last_role:
                    print("No previous login request to repeat. Use login admin/operator first.")
                else:
                    print(f"Replay of prior {last_role} credential submission requires explicit confirmation.")
                    if input("Type 'yes' to open a fresh connection and resend: ").strip().lower() == 'yes':
                        client.close()
                        client = ModbusTcpClient(args.host, port=args.port, timeout=3)
                        connection_open = bool(client.connect())
                        requested_role = None
                        if connection_open:
                            acknowledged = do_login(client, args.unit, role=last_role)
                            if acknowledged:
                                requested_role = last_role
                            print("Write ACK only; authentication/replay weakness NOT established.")
                        else:
                            print("Reconnect failed; no replay sent.")
                continue
            if cmd == "quit":
                break
            elif cmd == "help":
                print(WRITE_HELP)
            elif cmd == "list":
                for e in known:
                    print(f"  {e['kind']:18s} 0x{e['address']:04x} count={e['count']}")
            elif cmd == "rescan":
                if connection_open:
                    poll_known(client, args.unit, known)
                else:
                    print("Disconnected; use connect first.")
            elif cmd == "login":
                if len(parts) != 2 or parts[1].lower() not in LOGINS:
                    print("Usage: login admin | login operator")
                    continue
                if not connection_open:
                    print("Disconnected; use connect first.")
                    continue
                role = parts[1].lower()
                last_role = role
                if do_login(client, args.unit, role=role):
                    requested_role = role
            elif cmd == "r":
                if not connection_open:
                    print("Disconnected; use connect first.")
                    continue
                if len(parts) != 4:
                    print("  Usage: r <kind> <addr> <count>")
                    continue
                _, kind, addr_s, count_s = parts
                do_read(client, args.unit, kind, parse_addr(addr_s), int(count_s))
            elif cmd == "w":
                if not connection_open:
                    print("Disconnected; use connect first.")
                    continue
                do_write(client, args.unit, parts[1:], args.no_confirm)
            else:
                print(f"  Unknown command '{cmd}'. Type 'help'.")
    finally:
        client.close()
        print("Connection closed.")


if __name__ == "__main__":
    main()

