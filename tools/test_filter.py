"""Run the real compiled curves.flt (ARM Thumb code) in unicorn on a 12-bit RAW
frame, the way CHDK would, and compare with an independent Python version.

usage: python -I test_filter.py <curves.flt> <profile.FLM> <raw16.npy|synthetic> <out_prefix> [rows]

Checks: module loads (header, relocations, all imports known), profile accepted,
no memory access outside the RAW buffer / module / its heap, output identical to
the Python reference, instruction count per pixel (speed estimate).
"""
import struct, sys, time
import numpy as np
from unicorn import *
from unicorn.arm_const import *

FLT, FLM, SRC, OUT = sys.argv[1:5]
ROWS_LIMIT = int(sys.argv[5]) if len(sys.argv) > 5 else None

W, H = 5344, 3950            # SX620 RAW (platform_camera.h)
BLACK, WHITE = 127, 4095
ROWLEN = W * 12 // 8

# ---------------------------------------------------------------- RAW frame
if SRC == 'synthetic':
    yy, xx = np.mgrid[0:H, 0:W]
    e = (xx / (W - 1))                                   # horizontal grey ramp in display units
    band = (yy * 8 // H)
    tint = np.array([[1, 1, 1], [1, .6, .4], [.4, 1, .5], [.4, .6, 1], [1, 1, .3], [1, .4, 1], [.3, 1, 1], [1, 1, 1]])
    rgb = e[..., None] ** 2.2 * tint[band]               # linear scene
    wb = np.array([2.0, 1.0, 1.55])
    rawrgb = rgb / wb
    raw = np.empty((H, W))
    raw[0::2, 0::2] = rawrgb[0::2, 0::2, 0]
    raw[0::2, 1::2] = rawrgb[0::2, 1::2, 1]
    raw[1::2, 0::2] = rawrgb[1::2, 0::2, 1]
    raw[1::2, 1::2] = rawrgb[1::2, 1::2, 2]
    rng = np.random.default_rng(1)
    raw = BLACK + raw * (WHITE - BLACK) + rng.normal(0, 3, raw.shape)
    raw16 = np.clip(np.round(raw), 0, 4095).astype(np.uint16)
else:
    raw16 = np.load(SRC).astype(np.uint16)
    assert raw16.shape == (H, W), raw16.shape
if ROWS_LIMIT:
    raw16 = raw16[:ROWS_LIMIT].copy()
rows = raw16.shape[0]


def pack12(a):
    a = a.astype(np.uint32)
    p0, p1, p2, p3 = a[:, 0::4], a[:, 1::4], a[:, 2::4], a[:, 3::4]
    out = np.empty((a.shape[0], a.shape[1] // 4, 6), np.uint8)
    out[..., 1] = p0 >> 4
    out[..., 0] = ((p0 & 15) << 4) | (p1 >> 8)
    out[..., 3] = p1 & 255
    out[..., 2] = p2 >> 4
    out[..., 5] = ((p2 & 15) << 4) | (p3 >> 8)
    out[..., 4] = p3 & 255
    return out.reshape(a.shape[0], -1)


def unpack12(b):
    b = b.reshape(b.shape[0], -1, 6).astype(np.uint32)
    out = np.empty((b.shape[0], b.shape[1] * 4), np.uint16)
    out[:, 0::4] = (b[..., 1] << 4) | (b[..., 0] >> 4)
    out[:, 1::4] = ((b[..., 0] & 15) << 8) | b[..., 3]
    out[:, 2::4] = (b[..., 2] << 4) | (b[..., 5] >> 4)
    out[:, 3::4] = ((b[..., 5] & 15) << 8) | b[..., 4]
    return out


packed = pack12(raw16)
assert np.array_equal(unpack12(packed), raw16)

# ---------------------------------------------------------------- module file
flt = open(FLT, 'rb').read()
magic, rev, entry, data_start, bss_size, reloc_start, import_start, import_size, mi_off = struct.unpack_from('<9I', flt, 0)
assert magic == 0x414C4643 and rev == 10

BASE = 0x00100000            # module
HEAP = 0x00200000            # malloc
STUB = 0x00300000            # imported functions (ARM 'bx lr')
DATA = 0x00380000            # imported data: conf, camera_sensor
STRS = 0x003C0000
RAW = 0x01000000
STOP = 0x00F00000
STACK = 0x00E00000

mu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
mu.mem_map(0, 0x00F01000)                         # low 15 MB: module, heap, stubs, stack
raw_bytes = packed.tobytes()
raw_map = (len(raw_bytes) + 0xFFFF) & ~0xFFFF
mu.mem_map(RAW, raw_map)
mu.mem_write(RAW, raw_bytes)

mod_len = reloc_start + bss_size
mu.mem_write(BASE, flt[:reloc_start])
mu.mem_write(BASE + reloc_start, b'\0' * bss_size)
for off in struct.unpack_from('<%dI' % ((import_start - reloc_start) // 4), flt, reloc_start):
    v = struct.unpack('<I', mu.mem_read(BASE + off, 4))[0]
    mu.mem_write(BASE + off, struct.pack('<I', (v + BASE) & 0xFFFFFFFF))

# conf + camera_sensor
CONF = DATA
SENSOR = DATA + 0x2000
import os
mu.mem_write(CONF + 0x6E4, struct.pack('<i', int(os.environ.get('FS_ENABLE', '1'))))                 # curve_enable = Custom
path = b'A/CHDK/CURVES/TEST.FLM\0'
mu.mem_write(CONF + 0x680, path)
mu.mem_write(SENSOR, struct.pack('<iiiIIII', int(os.environ.get('FS_BPP', '12')), BLACK, WHITE, rows, W, ROWLEN, ROWLEN * rows))

# imports
names = {0x7c70d921: 'conf', 0x7c6e3af1: 'free', 0x780bdfd5: 'camera_sensor', 0x7c4a08bc: 'get_raw_image_addr',
         0x0c40a4c5: 'get_tick_count', 0x3bb5caa6: '__aeabi_idiv', 0x573e6185: 'malloc', 0x0a341a17: 'fopen',
         0x0a3599f1: 'fread', 0x4fdbfe35: 'fclose', 0x74223c20: 'strncmp', 0x74223b94: 'strncpy', 0x7fa3da3a: 'strcpy', 0x6d235989: 'dcache_clean_all', 0x67ab0760: 'get_property_case'}
addr_of = {'conf': CONF, 'camera_sensor': SENSOR}
stubs = {}
w = struct.unpack_from('<%dI' % (import_size // 4), flt, import_start)
i = 0
n_stub = 0
while i < len(w):
    h = w[i]; i += 1
    cnt = w[i] >> 24
    name = names.get(h)
    assert name, 'unknown import %08x' % h
    if name not in addr_of:
        a = STUB + 16 * n_stub; n_stub += 1
        mu.mem_write(a, struct.pack('<I', 0xE12FFF1E))     # bx lr (ARM)
        addr_of[name] = a; stubs[a] = name
    for _ in range(cnt):
        off = w[i] & 0xFFFFFF; i += 1
        v = struct.unpack('<I', mu.mem_read(BASE + off, 4))[0]
        mu.mem_write(BASE + off, struct.pack('<I', (v + addr_of[name]) & 0xFFFFFFFF))
mu.mem_write(STOP, struct.pack('<I', 0xE12FFF1E))

WBP = [int(v) for v in os.environ.get('FS_WB', '941,1610,1627').split(',')]   # PROPCASE 282: G, R, B (CHDK dng.c)
heap = [HEAP]
allocs = {}
files = {}
calls = {}
profile = open(FLM, 'rb').read()


def cstr(a, n=256):
    b = bytes(mu.mem_read(a, n))
    return b[:b.index(0)]


def on_stub(uc, addr, size, user):
    name = stubs.get(addr)
    if not name:
        return
    calls[name] = calls.get(name, 0) + 1
    r0, r1, r2, r3 = (uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
    ret = 0
    if name == 'malloc':
        ret = heap[0]; allocs[ret] = r0; heap[0] = (heap[0] + r0 + 15) & ~15
    elif name == 'free':
        allocs.pop(r0, None)
    elif name == 'fopen':
        p = cstr(r0)
        ret = 0x7000 if p == path[:-1] else 0
        files[ret] = 0
    elif name == 'fread':
        fd = r3; n = r1 * r2; pos = files[fd]
        chunk = profile[pos:pos + n]
        uc.mem_write(r0, chunk); files[fd] = pos + len(chunk); ret = len(chunk) // max(r1, 1)
    elif name == 'fclose':
        ret = 0
    elif name == 'get_raw_image_addr':
        ret = RAW
    elif name == 'get_tick_count':
        ret = 1000
    elif name == '__aeabi_idiv':
        a = r0 - (1 << 32) if r0 & 0x80000000 else r0
        b = r1 - (1 << 32) if r1 & 0x80000000 else r1
        q = abs(a) // abs(b)
        ret = q if (a >= 0) == (b >= 0) else -q
    elif name == 'dcache_clean_all':
        ret = 0
    elif name == 'get_property_case':
        assert r0 == 282 and r2 >= 12, (r0, r2)
        uc.mem_write(r1, struct.pack('<3i', *WBP)); ret = 0
    elif name == 'strncmp':
        ret = 1
    else:
        raise RuntimeError('unexpected call ' + name)
    uc.reg_write(UC_ARM_REG_R0, ret & 0xFFFFFFFF)


bad = []


def on_mem(uc, access, addr, size, value, user):
    ok = (BASE <= addr < BASE + mod_len) or (RAW <= addr < RAW + len(raw_bytes)) or (STACK - 0x10000 <= addr < STACK) \
         or any(a <= addr < a + n for a, n in allocs.items()) or (CONF <= addr < CONF + 0x1000) or (SENSOR <= addr < SENSOR + 0x100) \
         or (0x7000 <= addr < 0x7004)
    if not ok and len(bad) < 20:
        bad.append((hex(uc.reg_read(UC_ARM_REG_PC)), 'W' if access == UC_MEM_WRITE else 'R', hex(addr), size))


mu.hook_add(UC_HOOK_CODE, on_stub, begin=STUB, end=STUB + 0x1000)
h_mem = mu.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, on_mem)

mi = BASE + mi_off
mod_image = bytes(mu.mem_read(BASE, mod_len))       # module as loaded, before any call
lib = struct.unpack('<I', mu.mem_read(mi + 36, 4))[0]
fn = struct.unpack('<9I', mu.mem_read(lib, 36))
init_mode, apply_ = fn[5], fn[6]


def call(f, count_blocks=False):
    mu.reg_write(UC_ARM_REG_CPSR, 0x1F)          # first: SP/LR are banked per mode
    mu.reg_write(UC_ARM_REG_SP, STACK)
    mu.reg_write(UC_ARM_REG_LR, STOP)
    mu.emu_start(f, STOP)


call(init_mode)
heap_ok = len(allocs) == 1 and list(allocs.values())[0] >= len(profile)
print('profile load      :', 'accepted' if heap_ok else 'REJECTED', allocs, calls)

# 1) memory-safety + speed on 8 rows with all hooks active from the start
cnt = [0]
def on_ins(uc, a, s_, u): cnt[0] += 1
h_ins = mu.hook_add(UC_HOOK_CODE, on_ins)
mu.mem_write(SENSOR, struct.pack('<iiiIIII', 12, BLACK, WHITE, 8, W, ROWLEN, ROWLEN * 8))
call(apply_)
mu.hook_del(h_ins)
print('bad memory access :', bad if bad else 'none')
per_px = cnt[0] / (8 * W)
print('instructions/pixel: %.1f  -> full frame %.0f M instructions' % (per_px, per_px * 5344 * 3950 / 1e6))
after = unpack12(np.frombuffer(bytes(mu.mem_read(RAW, len(raw_bytes))), np.uint8).reshape(rows, ROWLEN))
print('rows 8.. untouched:', np.array_equal(after[8:], raw16[8:]), ' rows 0-7 changed:', not np.array_equal(after[:8], raw16[:8]))
# 2) full run, same seed as the reference
mu.hook_del(h_mem)
mu.mem_write(RAW, raw_bytes)
mu.mem_write(SENSOR, struct.pack('<iiiIIII', int(os.environ.get('FS_BPP', '12')), BLACK, WHITE, rows, W, ROWLEN, ROWLEN * rows))
mu.mem_write(BASE, mod_image)                        # module statics (seed) as freshly loaded
call(init_mode)
t0 = time.time()
call(apply_)
t1 = time.time()
out = unpack12(np.frombuffer(bytes(mu.mem_read(RAW, len(raw_bytes))), np.uint8).reshape(rows, ROWLEN))
print('output unchanged  :', np.array_equal(out, raw16))
print('emulated apply    : %.1f s for %d rows' % (t1 - t0, rows))

# ---------------------------------------------------------------- Python reference
hdr = struct.unpack_from('<IHHHHH', profile, 0)
pver, pblack, pwhite, vig, grain_on = hdr[1], hdr[2], hdr[3], hdr[4], hdr[5]
mulq = invq = None
if pver == 2:
    rng_ = pwhite - pblack
    gq = [8192, 4096, 6349]
    if all(v > 0 for v in WBP):
        r_ = WBP[1] * 4096 // WBP[0]; b_ = WBP[2] * 4096 // WBP[0]
        if 2048 <= r_ <= 20480 and 2048 <= b_ <= 20480: gq = [r_, 4096, b_]
    cpos = [0, 1, 1, 2]
    mulq = np.array([gq[c] * 4095 // (2 * rng_) for c in cpos], np.int64)
    invq = np.array([(2 * rng_ * 4096 // 4095) * 4096 // gq[c] for c in cpos], np.int64)
    print('v2 white balance  : gains R %.3f B %.3f' % (gq[0] / 4096, gq[2] / 4096))
luts = np.frombuffer(profile, '<u2', 4 * 4096, 32).reshape(4, 4096).astype(np.int64)
amp = np.frombuffer(profile, '<u2', 64, 32 + 4 * 4096 * 2).astype(np.int64)

seed = (0x12345678 ^ 1000) or 0x12345678


def c_div(a, b):      # C integer division (toward zero)
    q = np.abs(a) // abs(b)
    return np.where((a >= 0) == (b >= 0), q, -q)


nblk = (W + 15) >> 4
cx, cy = W >> 1, rows >> 1
u = np.arange(nblk) * 16 + 8 - cx
uu = c_div(u * 4096, cx)
u2 = ((uu * uu) & 0xFFFFFFFF) >> 12
colgain = 4096 - ((vig * u2) >> 13)
ref = raw16.astype(np.int64).copy()
xs = np.arange(W)
noise_row = np.zeros(W // 2, np.int64)
for y in range(rows):
    v = y - cy
    vv = int(c_div(np.array([v * 4096]), cy)[0])
    v2 = ((vv * vv) & 0xFFFFFFFF) >> 12
    gy = 4096 - ((vig * v2) >> 13)
    rowgain = (colgain * gy) >> 12
    if not (y & 1):
        rs = np.empty(W // 4, np.int64)
        x = seed
        for k in range(W // 4):
            x ^= (x << 13) & 0xFFFFFFFF; x ^= x >> 17; x ^= (x << 5) & 0xFFFFFFFF
            rs[k] = x
        seed = x
        a = (((rs & 255) + ((rs >> 8) & 255)) - 255) >> 1
        b = ((((rs >> 16) & 255) + (rs >> 24)) - 255) >> 1
        noise_row[0::2] = a if grain_on else 0
        noise_row[1::2] = b if grain_on else 0
    p = ref[y]
    g = rowgain[xs >> 4]
    lut = np.where(xs & 1, (y & 1) * 2 + 1, (y & 1) * 2)
    n = noise_row[xs >> 1]
    if pver == 2:
        uu_ = np.where(p > pblack, np.minimum((((p - pblack) * g) >> 12) * mulq[lut] >> 12, 4095), 0)
        t = luts[lut, uu_]
        o = np.clip(t + ((n * amp[t >> 6]) >> 8), 0, 4095)
        ref[y] = np.minimum(pblack + ((o * invq[lut]) >> 12), 4095)
        continue
    p = np.where(p > pblack, pblack + (((p - pblack) * g) >> 12), p)
    p = luts[lut, p]
    p = p + ((n * amp[p >> 6]) >> 8)
    ref[y] = np.clip(p, 0, 4095)

same = np.array_equal(out.astype(np.int64), ref)
print('matches reference :', same, '' if same else 'max diff %d, %d px differ' % (np.abs(out - ref).max(), (out != ref).sum()))

np.save(OUT + '_in.npy', raw16)
np.save(OUT + '_out.npy', out)
