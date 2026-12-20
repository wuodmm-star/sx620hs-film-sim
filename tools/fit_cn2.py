"""Fit RAW-side tables (FLM version 2, white-balanced scale) so that the camera's own JPEG
shows the 'Provia -> Classic Neg' look.

  L (white-balanced camera RGB, linear, green clip = 1), from a plain DNG
  camera JPEG of L      = dev(L)                       (fit_dev.py model)
  target                = LUT(dev(L))
  camera JPEG with film = canon_sat(dev(f(L)))         f: per-channel monotone curves (the tables)
  canon_sat: Canon My Colors custom saturation -2, measured from two JPEGs of the same scene

usage: python -I fit_cn2.py lut.cube dev.json plain.DNG plain.JPG sat-2.JPG out.json
"""
import json, sys
import numpy as np
import torch
sys.path.insert(0, __file__.replace('\\', '/').rsplit('/', 1)[0])
import fit_dev as D, fit_film as F, fit_cn as C

NKF = 14
XMAX = 2.0
KF = (torch.linspace(0, 1, NKF, dtype=torch.float64) ** 2) * XMAX     # knots, dense in shadows


def f_curve(L, p):
    """p: (3, NKF) -> monotone, f(0) = 0; identity when p = log(expm1(step))"""
    v = torch.cat([torch.zeros(3, 1, dtype=torch.float64), torch.cumsum(torch.nn.functional.softplus(p), 1)], 1)[:, 1:]
    v = torch.cat([torch.zeros(3, 1, dtype=torch.float64), v], 1)          # value at knot 0 = 0
    s = torch.sqrt(torch.clamp(L, 0, XMAX)); k = torch.sqrt(KF)
    pos = torch.clamp(s / k[-1] * (NKF - 1), 0, NKF - 1 - 1e-6); i = pos.floor().long(); fr = pos - i
    out = [v[c, i[:, c]] * (1 - fr[:, c]) + v[c, i[:, c] + 1] * fr[:, c] for c in range(3)]
    return torch.stack(out, 1), v


def init_p():
    steps = (KF[1:] - KF[:-1]).clamp_min(1e-6)
    return torch.log(torch.expm1(steps)).repeat(3, 1).clone()


if __name__ == '__main__':
    cube, devj, dng, jpg, jsat, outp = sys.argv[1:7]
    lut = C.load_cube(cube)
    dev = D.dev_from_json(json.load(open(devj)))
    # 1) Canon saturation -2: plain JPEG -> sat-2 JPEG of the same scene
    A, B = F.load_pair(jpg, jsat)
    Psat, lsat = F.fit(A, B, 1200)
    rs = F.report(Psat)
    print('canon sat-2: saturation x%.3f, deltaE %.2f' % (rs['saturation'], lsat))
    # 2) samples of L from the plain DNG (all flat blocks + a spread of colours)
    cam, jp, gain = D.pairs(dng, jpg, verbose=False)
    rng = np.random.default_rng(0)
    L = cam[rng.choice(len(cam), min(30000, len(cam)), replace=False)]
    extra = rng.random((12000, 3)) ** 2.2 * np.array([1.0, 1.0, 1.0])     # synthetic colours too
    L = torch.tensor(np.concatenate([L, extra]))
    with torch.no_grad():
        base = torch.clamp(dev(L), 0, 1)
        T = torch.tensor(C.apply_cube(base.numpy(), lut))
        Tl = F.rgb_to_lab(T)
        de0 = float(torch.sqrt(((F.rgb_to_lab(base) - Tl) ** 2).sum(1)).mean())
    results = {}
    for use_sat in (True, False):
        p = init_p().requires_grad_()
        opt = torch.optim.Adam([p], lr=0.02)
        for it in range(2500):
            opt.zero_grad()
            fl, v = f_curve(L, p)
            Y = torch.clamp(dev(fl), 0, 1)
            if use_sat: Y = F.model(Y, Psat)[0]
            de = torch.sqrt(((F.rgb_to_lab(Y) - Tl) ** 2).sum(1) + 1e-6).mean()
            smooth = ((v[:, 2:] - 2 * v[:, 1:-1] + v[:, :-2]) ** 2).sum() * 20
            (de + smooth).backward(); opt.step()
        results[use_sat] = (float(de), p.detach().clone())
        print('fit with canon sat-2 = %s: deltaE %.2f (no film %.2f)' % (use_sat, float(de), de0))
    use_sat = results[True][0] < results[False][0] - 0.2
    de, p = results[use_sat]
    with torch.no_grad():
        _, v = f_curve(torch.zeros(1, 3, dtype=torch.float64), p)
    out = {'knots_lin': KF.tolist(), 'xmax': XMAX, 'f': v.tolist(), 'canon_sat_minus2': bool(use_sat),
           'deltaE_nofilm': round(de0, 2), 'deltaE_fit': round(de, 2), 'wb_gain_dng': gain.tolist(),
           'source': 'Provia to Classic Neg sRGB.cube (abpy/FujifilmCameraProfiles, CC BY-NC-SA 4.0)'}
    json.dump(out, open(outp, 'w'), indent=1)
    print('chosen: canon sat-2 =', use_sat, ' deltaE', round(de, 2))
