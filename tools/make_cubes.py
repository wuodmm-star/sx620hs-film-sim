"""Colour-cube films (CHDK v6): NAME.FLM (RAW tables = identity, live look = My Colors Neutral)
+ NAME.CUB (replaces Canon's Neutral 10x10x10 table in RAM).

Cube word: (Y & 1023) << 20 | (Cb & 1023) << 10 | (Cr & 1023), node i = r + 10 g + 100 b,
input RGB = 64 * index (0..576). Canon's own tables are read from the ROM dump.

usage: python -I make_cubes.py <outdir> [test]
"""
import os, struct, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import make_profiles as MP

ROM = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'live', 'rom_live.bin')
NEUTRAL, OFF = 0xFF7A15C0, 0xFF77FC40


def rom_cube(addr):
    d = open(ROM, 'rb').read()
    return np.frombuffer(d[addr - 0xFF000000:addr - 0xFF000000 + 4000], '<u4').copy()


def unpack(w):
    Y = ((w >> 20) & 1023).astype(int); cb = ((w >> 10) & 1023).astype(int); cr = (w & 1023).astype(int)
    return Y, np.where(cb > 511, cb - 1024, cb), np.where(cr > 511, cr - 1024, cr)


def pack(Y, cb, cr):
    Y = np.clip(np.round(Y), 0, 1023).astype(np.int64)
    cb = np.clip(np.round(cb), -512, 511).astype(np.int64); cr = np.clip(np.round(cr), -512, 511).astype(np.int64)
    return ((Y << 20) | ((cb & 1023) << 10) | (cr & 1023)).astype('<u4')


def write_cub(path, words):
    assert words.shape == (1000,) and not np.any(words & 0xC0000000)
    open(path, 'wb').write(b'FCB1' + words.astype('<u4').tobytes())


def write_flm(path, name, icon=(15, 1)):
    MP.ICON.setdefault(name, icon)
    hdr = struct.pack('<IHHHHH9H', 0x314D5346, 1, MP.BLACK, MP.WHITE, 0, 0, *MP.live_words({'mc': 2}, name))
    ident = np.arange(4096, dtype='<u2')
    data = hdr + ident.tobytes() * 4 + np.zeros(64, '<u2').tobytes()
    assert len(data) == 32928
    open(path, 'wb').write(data)


if __name__ == '__main__':
    out = sys.argv[1]; os.makedirs(out, exist_ok=True)
    neu = rom_cube(NEUTRAL)
    if 'test' in sys.argv:
        # step 1: byte-identical copy of Canon's Neutral table -> no visible change
        write_cub(os.path.join(out, 'CUBEID.CUB'), neu); write_flm(os.path.join(out, 'CUBEID.FLM'), 'CUBEID')
        # step 2: obvious cold tint, same table shifted to blue
        Y, cb, cr = unpack(neu)
        write_cub(os.path.join(out, 'CUBECOLD.CUB'), pack(Y, cb + 45, cr - 25))
        write_flm(os.path.join(out, 'CUBECOLD.FLM'), 'CUBECOLD', icon=(4, 1))
        Y2, cb2, cr2 = unpack(pack(Y, cb + 45, cr - 25))
        print('identity roundtrip exact:', np.array_equal(pack(*unpack(neu)), neu))
        print('grey node (5,5,5): neutral', unpack(neu[555:556]), ' cold', (Y2[555], cb2[555], cr2[555]))
    if 'cneg' in sys.argv:
        # Classic Neg as a Canon colour table: node input RGB = 64*index, white ~ 510 (measured 12-20:
        # cube unit = 0.5 JPEG level). out = LUT(in) for in <= white, identity slope above.
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import fit_cn
        lut = fit_cn.load_cube(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dl_classicneg', 'provia_to_classicneg_srgb.cube'))
        WH = 510.0
        idx = np.arange(1000); r, g, b = idx % 10, (idx // 10) % 10, idx // 100
        rgb = np.stack([r, g, b], 1) * 64.0 / WH
        c = np.clip(rgb, 0, 1)
        o = (fit_cn.apply_cube(c, lut) + (rgb - c)) * WH
        Y = 0.299 * o[:, 0] + 0.587 * o[:, 1] + 0.114 * o[:, 2]
        words = pack(Y, (o[:, 2] - Y) / 1.772, (o[:, 0] - Y) / 1.402)
        write_cub(os.path.join(out, 'CLASNEG.CUB'), words)
        
        hdr = struct.pack('<IHHHHH9H', 0x314D5346, 1, MP.BLACK, MP.WHITE, 900, 1, *MP.live_words({'mc': 2}, 'CLASNEG'))
        data = hdr + np.arange(4096, dtype='<u2').tobytes() * 4 + MP.grain_amp(0.018).astype('<u2').tobytes()
        assert len(data) == 32928
        open(os.path.join(out, 'CLASNEG.FLM'), 'wb').write(data)
        Yo, cbo, cro = unpack(rom_cube(OFF)); Yn, cbn, crn = unpack(words)
        for n_ in (0, 555, 999, 9, 90, 900):
            print('node', n_, 'canon off', (Yo[n_], cbo[n_], cro[n_]), ' cneg', (Yn[n_], cbn[n_], crn[n_]))
    for f in sorted(os.listdir(out)):
        print(f, os.path.getsize(os.path.join(out, f)))
