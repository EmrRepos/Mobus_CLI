"""
Try every standard byte/word order for a given set of 16-bit register
values, as float32 or float64, and print all candidate interpretations
so you can spot which one gives a sane engineering value.
"""
import struct

def regs_to_bytes(regs):
    # each register is a big-endian 16-bit word on the wire
    b = b''
    for r in regs:
        b += struct.pack('>H', r)
    return b

def try_float32(regs):
    assert len(regs) == 2
    raw = regs_to_bytes(regs)  # 4 bytes, order = reg0_hi,reg0_lo,reg1_hi,reg1_lo = 1,2,3,4
    orders = {
        'ABCD (big-endian)':      raw,
        'DCBA (little-endian)':   raw[::-1],
        'BADC (byte-swapped)':    bytes([raw[1],raw[0],raw[3],raw[2]]),
        'CDAB (word-swapped)':    bytes([raw[2],raw[3],raw[0],raw[1]]),
    }
    for name, b in orders.items():
        try:
            val = struct.unpack('>f', b)[0]
            print(f"  {name:22s} -> {val}")
        except Exception as e:
            print(f"  {name:22s} -> error {e}")

def try_float64(regs):
    assert len(regs) == 4
    raw = regs_to_bytes(regs)  # 8 bytes
    orders = {
        'big-endian (1-8)':      raw,
        'little-endian (8-1)':   raw[::-1],
        'byte-swapped':          bytes([raw[1],raw[0],raw[3],raw[2],raw[5],raw[4],raw[7],raw[6]]),
        'word-swapped':          bytes([raw[6],raw[7],raw[4],raw[5],raw[2],raw[3],raw[0],raw[1]]),
    }
    for name, b in orders.items():
        try:
            val = struct.unpack('>d', b)[0]
            print(f"  {name:22s} -> {val}")
        except Exception as e:
            print(f"  {name:22s} -> error {e}")

if __name__ == '__main__':
    import sys
    # Example: two of the real register values we saw written to 0x12c3
    # (write multiple registers payload 046b2934bb -> addr 0x12c3 count 2 values [0x2934, 0xbb??])
    print("Example: registers [0x2934, 0xbb10] as float32:")
    try_float32([0x2934, 0xbb10])
