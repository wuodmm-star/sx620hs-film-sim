"""All colour-table films (Fuji + Ricoh) for the CHDK v6 camera table.

Sources (downloaded 12-20, not redistributed):
  abpy/FujifilmCameraProfiles 'Provia to X sRGB.cube' (CC BY-NC-SA 4.0): Classic Neg, Nostalgic Neg, Bleach Bypass
  bastibe/Darktable-Film-Simulation-Panel styles: other Fuji looks (relative to its Provia style),
      Ricoh looks (relative to its Ricoh Standard style). Checked: style o base^-1 matches the three
      abpy tables to deltaE 2.0-2.9.
Each film: NAME.FLM (RAW identity + optional grain/vignette, live = My Colors Neutral) + NAME.CUB.

usage: python -I make_looks.py <outdir>
"""
import os, struct, sys
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dtstyle_look as D, fit_cn, make_cubes as C, make_profiles as MP

DL = os.path.join(HERE, 'dl_looks'); DLC = os.path.join(HERE, 'dl_classicneg')
WH = 510.0

#        name       source                                        base       icon(body,band) grain  vig  mono
FILMS = [
    ('CLASNEG',  ('cube', DLC + '/provia_to_classicneg_srgb.cube'), None,      (7, 2),   0.018, 900, False),
    ('NOSTALG',  ('cube', DL + '/provia_to_nostalgicneg_srgb.cube'), None,     (16, 10), 0.015, 700, False),
    ('BLEACH',   ('cube', DL + '/provia_to_bleachbypass_srgb.cube'), None,     (14, 13), 0.020, 900, False),
    ('ASTIA',    ('dt', 'Fuji_Astia'),                 'Fuji_Provia',          (19, 2),  0.0,   0,   False),
    ('CHROME',   ('dt', 'Fuji_Classic Chrome'),        'Fuji_Provia',          (13, 15), 0.010, 600, False),
    ('ETERNA',   ('dt', 'Fuji_Eterna'),                'Fuji_Provia',          (10, 14), 0.010, 500, False),
    ('PRONEGHI', ('dt', 'Fuji_Pro Neg High'),          'Fuji_Provia',          (9, 15),  0.0,   0,   False),
    ('PRONEGST', ('dt', 'Fuji_Pro Neg Std'),           'Fuji_Provia',          (9, 2),   0.0,   0,   False),
    ('REALA',    ('dt', 'Fuji_Reala Ace'),             'Fuji_Provia',          (12, 2),  0.0,   0,   False),
    ('VELVIA',   ('dt', 'Fuji_Velvia'),                'Fuji_Provia',          (6, 3),   0.0,   0,   False),
    ('RPOSI',    ('dt', 'Ricoh_Positive Film'),        'Ricoh_Standard',       (15, 4),  0.0,   400, False),
    ('RNEGA',    ('dt', 'Ricoh_Negative Film'),        'Ricoh_Standard',       (9, 4),   0.012, 500, False),
    ('RRETRO',   ('dt', 'Ricoh_Retro'),                'Ricoh_Standard',       (17, 4),  0.018, 900, False),
    ('RBLEACH',  ('dt', 'Ricoh_Bleach Bypass'),        'Ricoh_Standard',       (14, 4),  0.018, 800, False),
    ('RCROSS',   ('dt', 'Ricoh_Cross Processing'),     'Ricoh_Standard',       (8, 4),   0.012, 700, False),
    ('RVIVID',   ('dt', 'Ricoh_Vivid'),                'Ricoh_Standard',       (6, 4),   0.0,   0,   False),
]


def inverse(f, y, it=40):
    x = y.copy()
    for _ in range(it):
        x = np.clip(x + 0.8 * (y - f(x)), 0, 1)
    return x


def look_fn(src, base):
    kind, ref = src
    if kind == 'cube':
        lut = fit_cn.load_cube(ref)
        return lambda rgb: fit_cn.apply_cube(rgb, lut)
    film = D.make_look(os.path.join(DL, ref + '.dtstyle'))
    b = D.make_look(os.path.join(DL, base + '.dtstyle'))
    return lambda rgb: film(inverse(b, rgb))


def lum(rgb):
    return D.dec(rgb) @ np.array([0.2126, 0.7152, 0.0722])


def exposure_fixed(look, limit=8.0):
    """if the look moves mid grey (0.45) by more than `limit` levels, expose its input so that
    mid grey keeps its brightness (the source style was measured at another exposure)"""
    g = np.array([[0.45, 0.45, 0.45]])
    y0 = lum(g)[0]
    shift = (D.enc(np.array([lum(look(g))[0]]))[0] - 0.45) * 255
    if abs(shift) <= limit:
        return look, 1.0, shift
    lo, hi = 0.25, 4.0
    for _ in range(40):
        k = np.sqrt(lo * hi)
        y = lum(look(D.enc(D.dec(g) * k)))[0]
        lo, hi = (k, hi) if y < y0 else (lo, k)
    k = np.sqrt(lo * hi)
    return (lambda rgb: look(np.clip(D.enc(D.dec(rgb) * k), 0, 1))), k, shift


def cube_words(look):
    idx = np.arange(1000); r, g, b = idx % 10, (idx // 10) % 10, idx // 100
    rgb = np.stack([r, g, b], 1) * 64.0 / WH
    c = np.clip(rgb, 0, 1)
    o = (np.clip(look(c), 0, 1) + (rgb - c)) * WH
    Y = 0.299 * o[:, 0] + 0.587 * o[:, 1] + 0.114 * o[:, 2]
    return C.pack(Y, (o[:, 2] - Y) / 1.772, (o[:, 0] - Y) / 1.402)


def film_file(name, icon, grain, vig):
    MP.ICON[name] = icon
    hdr = struct.pack('<IHHHHH9H', 0x314D5346, 1, MP.BLACK, MP.WHITE, vig, 1 if grain > 0 else 0,
                      *MP.live_words({'mc': 2}, name))
    amp = MP.grain_amp(grain) if grain > 0 else np.zeros(64)
    data = hdr + np.arange(4096, dtype='<u2').tobytes() * 4 + amp.astype('<u2').tobytes()
    assert len(data) == 32928
    return data


if __name__ == '__main__':
    out = sys.argv[1]; os.makedirs(out, exist_ok=True)
    rng = np.random.default_rng(0); test = rng.random((3000, 3))
    for name, src, base, icon, grain, vig, mono in FILMS:
        assert len(name) <= 8 and name.isupper()
        look, k, shift = exposure_fixed(look_fn(src, base))
        if k != 1.0: print('  %s: mid grey moved %+.0f levels -> input exposure x%.2f' % (name, shift, k))
        w = cube_words(look)
        C.write_cub(os.path.join(out, name + '.CUB'), w)
        open(os.path.join(out, name + '.FLM'), 'wb').write(film_file(name, icon, grain, vig))
        ch = np.abs(look(test) - test).mean() * 255
        print('%-9s mean change %.1f levels' % (name, ch))
