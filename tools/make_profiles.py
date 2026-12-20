"""Make film filter profiles (.FLM) for the 12-bit curves module (filmsim/curves.c).

Each profile = 4 tables (Bayer R, G, G, B) mapping a RAW value 0..4095 to a new RAW
value, plus a 64-entry grain amplitude table and the vignette strength.

The curves are designed on a display-like scale: RAW -> linear (black/white),
times a typical daylight white-balance gain for that channel, -> gamma 1/2.2,
apply the film curve, back again. So "lift the blacks by 4 %" means roughly 4 %
of the final picture's brightness range.

usage: python -I make_profiles.py <out_dir>
"""
import struct, sys, os
import numpy as np

BLACK, WHITE = 127, 4095
WB = {'R': 2.0, 'G': 1.0, 'B': 1.55}     # typical daylight RAW gains; refined from a real DNG later
GAMMA = 2.2


def smooth(x, a, b):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def pchip(xp, yp):
    """Monotone cubic (Fritsch-Carlson) through control points: smooth, no kinks, no overshoot."""
    xp = np.asarray(xp, float); yp = np.asarray(yp, float)
    h = np.diff(xp); d = np.diff(yp) / h
    m = np.zeros_like(yp)
    m[0], m[-1] = d[0], d[-1]
    for k in range(1, len(xp) - 1):
        if d[k - 1] * d[k] > 0:
            w1, w2 = 2 * h[k] + h[k - 1], h[k] + 2 * h[k - 1]
            m[k] = (w1 + w2) / (w1 / d[k - 1] + w2 / d[k])
    def f(x):
        x = np.clip(np.asarray(x, float), xp[0], xp[-1])
        k = np.clip(np.searchsorted(xp, x) - 1, 0, len(h) - 1)
        t = (x - xp[k]) / h[k]
        h00 = 2*t**3 - 3*t**2 + 1; h10 = t**3 - 2*t**2 + t; h01 = -2*t**3 + 3*t**2; h11 = t**3 - t**2
        return h00*yp[k] + h10*h[k]*m[k] + h01*yp[k+1] + h11*h[k]*m[k+1]
    return f


def film_curve(points):
    """points: output values at display input 0, .25, .5, .75, 1"""
    return pchip([0, .25, .5, .75, 1], points)


def channel_lut(ch, curve, tint_sh=0.0, tint_mid=0.0, tint_hi=0.0):
    """tint_*: added to this channel's display value in shadows / mids / highlights."""
    v = np.arange(4096, dtype=np.float64)
    lin = np.clip((v - BLACK) / (WHITE - BLACK), 0, None)
    x = lin * WB[ch]                      # may exceed 1 under other light (e.g. red under tungsten)
    e = x ** (1 / GAMMA)
    ec = np.minimum(e, 1.0)
    y = curve(ec)
    y = y + tint_sh * (1 - smooth(ec, 0.0, 0.45)) + tint_mid * np.exp(-((ec - 0.5) / 0.22) ** 2) \
          + tint_hi * smooth(ec, 0.55, 1.0)
    y = np.clip(y, 0, None) + np.maximum(e - 1.0, 0)   # above the assumed white: keep gradation
    lin2 = (y ** GAMMA) / WB[ch]
    # values at or below black (sensor noise floor) get the same lifted black, so
    # dark noise does not flicker between "black" and "lifted black"
    out = BLACK + lin2 * (WHITE - BLACK)
    return np.clip(np.round(out), 0, 4095).astype(np.uint16)


def grain_amp(strength):
    """amplitude table indexed by output RAW value >> 6. strength = grain std in
    display units (0.01 = 1 % of the brightness range) at mid-grey."""
    amp = np.zeros(64)
    for i in range(64):
        v = i * 64 + 32
        lin = max((v - BLACK) / (WHITE - BLACK), 1e-4)
        e = min(lin * WB['G'], 1) ** (1 / GAMMA)
        shape = 4 * e * (1 - e) * 0.8 + 0.2               # strongest in the mid-tones
        d_lin_d_e = GAMMA * e ** (GAMMA - 1) / WB['G']   # display step -> linear step
        std_raw = strength * shape * d_lin_d_e * (WHITE - BLACK)
        amp[i] = std_raw * 256 / 52.0                    # module noise std is about 52
    return np.clip(np.round(amp), 0, 1024).astype(np.uint16)


# live: Canon colour settings the camera core sets while this film is chosen (P mode),
# so the live view shows the tone: wb = white balance (1 daylight, 2 shade, 3 cloudy,
# 4 tungsten, 5 fluorescent), mc = My Colors (3 B/W, 5 positive film, 11 custom),
# sat/con/r/g/b = custom colour steps -2..2 (only used with mc=11).
# The colour cast mostly comes from these live settings; the RAW tables add the tone
# curve, small split tints, grain and vignette (not visible in the live view).
PROFILES = {
    # --- Fujifilm-style ---
    'ACROS':   dict(curve=[0.00, 0.22, 0.50, 0.80, 1.00], grain=0.025, vig=900,
                    live=dict(mc=3)),
    # CHROME, CLASNEG, ETERNA, VELVIA, ASTIA, BLEACH and the Ricoh looks are colour-table films now
    # (make_looks.py); the old RAW-curve versions were removed 12-20
    'HICONBW': dict(curve=[0.00, 0.10, 0.45, 0.90, 1.00], grain=0.045, vig=1800,
                    live=dict(mc=3)),
    # --- earlier ones ---
    'WARM':    dict(curve=[0.06, 0.29, 0.53, 0.75, 0.96],
                    R=dict(tint_mid=0.020, tint_hi=0.025), G=dict(tint_hi=0.010), B=dict(tint_mid=-0.015, tint_hi=-0.035),
                    grain=0.020, vig=1400, live=dict(wb=3, mc=11, con=-1)),
    'COOL':    dict(curve=[0.03, 0.25, 0.50, 0.77, 0.98],
                    R=dict(tint_sh=-0.010), G=dict(), B=dict(tint_sh=0.010),
                    grain=0.012, vig=700, live=dict(wb=4, mc=0)),
    'GREEN':   dict(curve=[0.03, 0.20, 0.50, 0.80, 0.99],
                    R=dict(tint_sh=-0.070, tint_mid=-0.020, tint_hi=0.015), G=dict(tint_sh=0.040, tint_mid=0.030), B=dict(tint_sh=0.035, tint_mid=0.010, tint_hi=-0.030),
                    grain=0.025, vig=1200, live=dict(mc=11, sat=-1, r=-1, g=2)),
    'FADE':    dict(curve=[0.14, 0.33, 0.53, 0.70, 0.88],
                    R=dict(tint_sh=0.020, tint_mid=0.030, tint_hi=0.025), G=dict(tint_sh=-0.010), B=dict(tint_mid=-0.030, tint_hi=-0.040),
                    grain=0.035, vig=2000, live=dict(mc=11, sat=-2, con=-2)),
}


# canister colours on the camera screen: (body, label band) as CHDK palette indexes
# 1 black 2 white 3 red 4 red dk 5 red lt 6 green 7 green dk 8 green lt 9 blue 10 blue dk
# 11 blue lt 12 grey 13 grey dk 14 grey lt 15 yellow 16 yellow dk 17 yellow lt 19 magenta
ICON = {
    'ACROS': (1, 2), 'HICONBW': (2, 1), 'CHROME': (13, 15), 'CLASNEG': (7, 2),
    'ETERNA': (10, 14), 'VELVIA': (6, 3), 'ASTIA': (19, 2), 'POSI': (15, 4),
    'NEGA': (9, 15), 'BLEACH': (14, 13), 'WARM': (16, 3), 'COOL': (11, 2),
    'GREEN': (8, 7), 'FADE': (17, 12),
}


def live_words(live, name=''):
    """reserved[0..8] of the header: marker, WB, My Colors, sat, contrast, R, G, B, 0"""
    keep16, keepc = 0xFFFF, 0x7FFF
    w = [0x4C56, live.get('wb', keep16), live.get('mc', keep16)]
    for k in ('sat', 'con', 'r', 'g', 'b'):
        v = live.get(k)
        w.append(keepc if v is None or live.get('mc') != 11 else (v & 0xFFFF))
    body, band = ICON.get(name, (15, 1))
    w.append(body | band << 8)                 # film canister icon colours (palette indexes)
    assert len(w) == 9
    return w


def fit2_luts(path):
    """version-2 tables from fit_cn2.py: index u -> L = u*2/4095 (white-balanced, green clip = 1),
    output f(L) on the same scale"""
    import json
    j = json.load(open(path))
    k = np.sqrt(np.array(j['knots_lin'])); xmax = j['xmax']
    u = np.arange(4096); L = u * 2.0 / 4095
    s = np.sqrt(np.clip(L, 0, xmax))
    out = []
    for c in (0, 1, 1, 2):
        v = np.array(j['f'][c])
        fl = np.interp(s, k, v)
        fl = np.where(L > xmax, v[-1] + (L - xmax), fl)          # above the fitted range: slope 1
        out.append(np.clip(np.round(fl / 2.0 * 4095), 0, 4095).astype(np.uint16))
    for l in out:                                              # keep strictly usable: monotone
        np.maximum.accumulate(l, out=l)
    return out


def build(name, p):
    R, G, B = p.get('R', {}), p.get('G', {}), p.get('B', {})
    if 'fit2' in p:
        luts = fit2_luts(p['fit2'])
        amp = grain_amp(p['grain'])
        hdr = struct.pack('<IHHHHH9H', 0x314D5346, 2, BLACK, WHITE, p['vig'], 1 if p['grain'] > 0 else 0, *live_words(p['live'], name))
        data = hdr + b''.join(l.astype('<u2').tobytes() for l in luts) + amp.astype('<u2').tobytes()
        assert len(data) == 32 + 4 * 4096 * 2 + 64 * 2
        check(luts)
        return data
    if 'curves' in p:                       # one fitted curve per channel (fit_cn.py)
        k = p['curves']['knots']
        cR, cG, cB = (pchip(k, p['curves'][ch]) for ch in 'RGB')
    else:
        cR = cG = cB = film_curve(p['curve'])
    luts = [channel_lut('R', cR, **R), channel_lut('G', cG, **G),
            channel_lut('G', cG, **G), channel_lut('B', cB, **B)]
    amp = grain_amp(p['grain'])
    hdr = struct.pack('<IHHHHH9H', 0x314D5346, 1, BLACK, WHITE, p['vig'], 1 if p['grain'] > 0 else 0, *live_words(p['live'], name))
    assert len(hdr) == 32
    data = hdr + b''.join(l.astype('<u2').tobytes() for l in luts) + amp.astype('<u2').tobytes()
    assert len(data) == 32 + 4 * 4096 * 2 + 64 * 2
    check(luts)
    return data


def check(luts):
    for l in luts:
        assert np.all(np.diff(l.astype(int)) >= 0), 'table not monotone'
        assert l.max() <= 4095


if __name__ == '__main__':
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    for n, p in PROFILES.items():
        d = build(n, p)
        open(os.path.join(out, n + '.FLM'), 'wb').write(d)
        print(n, len(d), 'bytes')
