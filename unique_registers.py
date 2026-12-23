import json
from collections import OrderedDict

reqs = json.load(open('modbus_requests.json'))

READ_FUNCS = {1:'coils', 2:'discrete_inputs', 3:'holding_registers', 4:'input_registers'}

seen = OrderedDict()
for r in reqs:
    func = r['func']
    if func not in READ_FUNCS:
        continue
    pdu = bytes.fromhex(r['pdu_hex'])
    addr = int.from_bytes(pdu[1:3], 'big')
    count = int.from_bytes(pdu[3:5], 'big')
    key = (func, addr, count)
    seen[key] = seen.get(key, 0) + 1

out = [{"func": f, "kind": READ_FUNCS[f], "address": a, "count": c, "times_seen": n}
       for (f,a,c), n in seen.items()]
out.sort(key=lambda x: (x['func'], x['address']))

json.dump(out, open('known_registers.json','w'), indent=2)
print(f"{len(out)} unique (function, address, count) reads found")
for kind in READ_FUNCS.values():
    n = sum(1 for o in out if o['kind']==kind)
    print(f"  {kind}: {n} unique addresses")
