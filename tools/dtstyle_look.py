"""Turn a darktable film-simulation style (bastibe/Darktable-Film-Simulation-Panel: a 'colorchecker'
module = 24 source->target Lab patches, plus a 'tonecurve' module) into a colour transform on
finished-photo sRGB values, so it can be baked into the camera's colour table.

Interpretation (checked against the abpy Classic Neg 3D LUT, see __main__):
  sRGB -> Lab (D50) -> thin-plate-spline patch mapping (darktable colorchecker) -> sRGB
  -> tone curve on each linear channel (tonecurve, 'RGB linked channels', monotone Hermite)
usage: python -I dtstyle_look.py style.dtstyle [check.cube photo.jpg]
"""
import base64, re, struct, sys, zlib
import numpy as np

M_SRGB_XYZD50 = np.array([[0.4360747, 0.3850649, 0.1430804],
                          [0.2225045, 0.7168786, 0.0606169],
                          [0.0139322, 0.0971045, 0.7141733]])
WD50 = np.array([0.9642, 1.0, 0.8249])


def dec(v): return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)
def enc(v): v = np.clip(v, 0, None); return np.where(v <= 0.0031308, v * 12.92, 1.055 * v ** (1 / 2.4) - 0.055)


def rgb2lab(rgb):
    xyz = dec(rgb) @ M_SRGB_XYZD50.T / WD50
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.stack([116 * f[:, 1] - 16, 500 * (f[:, 0] - f[:, 1]), 200 * (f[:, 1] - f[:, 2])], 1)


def lab2rgb(lab, linear=False):
    fy = (lab[:, 0] + 16) / 116; fx = fy + lab[:, 1] / 500; fz = fy - lab[:, 2] / 200
    f = np.stack([fx, fy, fz], 1)
    xyz = np.where(f > 6 / 29, f ** 3, 3 * (6 / 29) ** 2 * (f - 4 / 29)) * WD50
    lin = xyz @ np.linalg.inv(M_SRGB_XYZD50).T
    return lin if linear else enc(lin)


def parse(path):
    s = open(path, encoding='utf-8').read()
    mods = {}
    for op, blob in re.findall(r'<operation>(\w+)</operation><op_params>gz\d\d([^<]+)</op_params>', s):
        mods[op] = zlib.decompress(base64.b64decode(blob))
    out = {}
    if 'colorchecker' in mods:
        raw = mods['colorchecker']; n = (len(raw) - 4) // 24
        f = np.array(struct.unpack('<%df' % (6 * n), raw[:24 * n])).reshape(6, n)
        num = struct.unpack('<i', raw[-4:])[0]
        out['src'] = f[0:3, :num].T; out['dst'] = f[3:6, :num].T
    if 'tonecurve' in mods:
        raw = mods['tonecurve']
        fl = struct.unpack('<120f', raw[:480]); it = struct.unpack('<%di' % ((len(raw) - 480) // 4), raw[480:])
        nn = it[0]
        out['curve'] = np.array(fl[:2 * nn]).reshape(nn, 2)
        out['curve_mode'] = it[6]
    return out


def tps_fit(src, dst):
    """darktable colorchecker: thin plate spline (r^2 log r) + affine, exact at the patches"""
    n = len(src)
    d = np.linalg.norm(src[:, None] - src[None], axis=2)
    K = np.where(d > 0, d * d * np.log(np.maximum(d, 1e-12)), 0)
    P = np.concatenate([np.ones((n, 1)), src], 1)
    A = np.zeros((n + 4, n + 4)); A[:n, :n] = K; A[:n, n:] = P; A[n:, :n] = P.T
    B = np.zeros((n + 4, 3)); B[:n] = dst - src            # model the change
    W = np.linalg.solve(A, B)

    def f(lab):
        dd = np.linalg.norm(lab[:, None] - src[None], axis=2)
        Kx = np.where(dd > 0, dd * dd * np.log(np.maximum(dd, 1e-12)), 0)
        return lab + Kx @ W[:n] + np.concatenate([np.ones((len(lab), 1)), lab], 1) @ W[n:]
    return f


def hermite_mono(x, y):
    x = np.asarray(x, float); y = np.asarray(y, float)
    h = np.diff(x); dlt = np.diff(y) / h
    m = np.zeros_like(y); m[1:-1] = np.where(dlt[:-1] * dlt[1:] > 0, (dlt[:-1] + dlt[1:]) / 2, 0)
    m[0], m[-1] = dlt[0], dlt[-1]
    for i in range(len(dlt)):
        if dlt[i] == 0: m[i] = m[i + 1] = 0; continue
        a, b = m[i] / dlt[i], m[i + 1] / dlt[i]
        if a * a + b * b > 9:
            t = 3 / np.sqrt(a * a + b * b); m[i] = t * a * dlt[i]; m[i + 1] = t * b * dlt[i]

    def f(v):
        v = np.asarray(v, float); out = np.interp(v, x, y)
        inside = (v >= x[0]) & (v <= x[-1])
        i = np.clip(np.searchsorted(x, v) - 1, 0, len(x) - 2)
        t = (v - x[i]) / h[i]
        h00 = 2 * t ** 3 - 3 * t ** 2 + 1; h10 = t ** 3 - 2 * t ** 2 + t; h01 = -2 * t ** 3 + 3 * t ** 2; h11 = t ** 3 - t ** 2
        hv = h00 * y[i] + h10 * h[i] * m[i] + h01 * y[i + 1] + h11 * h[i] * m[i + 1]
        out = np.where(inside, hv, np.where(v > x[-1], y[-1] + (v - x[-1]) * m[-1], out))
        return out
    return f


def make_look(path, use_curve=True):
    p = parse(path)
    tps = tps_fit(p['src'], p['dst']) if 'src' in p else (lambda lab: lab)
    curve = hermite_mono(p['curve'][:, 0], p['curve'][:, 1]) if (use_curve and 'curve' in p) else None

    def look(rgb):                       # rgb: N x 3 sRGB 0..1 -> N x 3 sRGB 0..1
        lin = lab2rgb(tps(rgb2lab(np.clip(rgb, 0, 1))), linear=True)
        if curve is not None: lin = curve(np.clip(lin, 0, None))
        return np.clip(enc(lin), 0, 1)
    return look


if __name__ == '__main__':
    p = parse(sys.argv[1])
    print('patches', len(p.get('src', [])), 'curve nodes', len(p.get('curve', [])), 'mode', p.get('curve_mode'))
    if len(sys.argv) > 3:
        sys.path.insert(0, __file__.replace('\\', '/').rsplit('/', 1)[0])
        import fit_cn, torch, fit_film as F
        from PIL import Image
        lut = fit_cn.load_cube(sys.argv[2])
        im = Image.open(sys.argv[3]).convert('RGB'); im = im.resize((480, int(480 * im.height / im.width)))
        A = np.asarray(im, float).reshape(-1, 3) / 255
        rng = np.random.default_rng(0); A = np.concatenate([A, rng.random((20000, 3))])
        T = fit_cn.apply_cube(A, lut)

        def de(x, y): return float(torch.sqrt(((F.rgb_to_lab(torch.tensor(x)) - F.rgb_to_lab(torch.tensor(y))) ** 2).sum(1)).mean())
        print('vs cube: no look %.2f' % de(A, T))
        for uc in (True, False):
            print('vs cube: dtstyle look (curve %s) %.2f' % (uc, de(make_look(sys.argv[1], uc)(A), T)))
