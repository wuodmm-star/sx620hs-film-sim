"""Fit the camera's CLASNEG film from the 'Provia -> Classic Neg' 3D LUT (abpy, CC BY-NC-SA).

Pairs: pixels of real SX620 photos (taken as the plain input) -> the same pixels put through
the LUT. Fit = per-channel tone curves + saturation (fit_film.py). Writes the fitted look
to out/clasneg_fit.json and a picture: plain | LUT (target) | what the camera can do.

usage: python -I fit_cn.py <lut.cube> <photo1.jpg> [photo2.jpg ...]
"""
import json, sys
import numpy as np
import torch
from PIL import Image
sys.path.insert(0, __file__.rsplit('\\', 1)[0].rsplit('/', 1)[0] if ('\\' in __file__ or '/' in __file__) else '.')
import fit_film as F


def load_cube(path):
    n = None; vals = []
    for line in open(path):
        t = line.split()
        if not t or t[0].startswith('#'): continue
        if t[0] == 'LUT_3D_SIZE': n = int(t[1]); continue
        if t[0][0].isdigit() or t[0][0] in '-.':
            vals.append([float(v) for v in t[:3]])
    lut = np.array(vals).reshape(n, n, n, 3)      # .cube: red changes fastest -> index [b][g][r]
    return lut


def apply_cube(rgb, lut):
    n = lut.shape[0]
    x = np.clip(rgb, 0, 1) * (n - 1)
    i = np.minimum(np.floor(x).astype(int), n - 2); f = x - i
    r, g, b = i[:, 0], i[:, 1], i[:, 2]; fr, fg, fb = f[:, :1], f[:, 1:2], f[:, 2:]
    out = 0
    for db in (0, 1):
        for dg in (0, 1):
            for dr in (0, 1):
                w = (fr if dr else 1 - fr) * (fg if dg else 1 - fg) * (fb if db else 1 - fb)
                out = out + w * lut[b + db, g + dg, r + dr]
    return out


def photo_pixels(path, size=640):
    im = Image.open(path).convert('RGB')
    im = im.resize((size, int(size * im.height / im.width)), Image.BILINEAR)
    return np.asarray(im, float) / 255


if __name__ == '__main__':
    lut = load_cube(sys.argv[1]); photos = sys.argv[2:]
    rng = np.random.default_rng(0)
    S = []
    for p in photos:
        a = photo_pixels(p).reshape(-1, 3)
        S.append(a[rng.choice(len(a), 25000, replace=False)])
    S.append(rng.random((15000, 3)))                  # plus the whole colour cube, so no colour is unseen
    S = np.concatenate(S); D = apply_cube(S, lut)
    base = float(torch.sqrt(((F.rgb_to_lab(torch.tensor(S)) - F.rgb_to_lab(torch.tensor(D))) ** 2).sum(1)).mean())
    P, loss = F.fit(S, D, 2000)
    r = F.report(P); r['deltaE_plain_vs_lut'] = round(base, 2); r['deltaE_fit_vs_lut'] = round(loss, 2)
    json.dump(r, open('out/clasneg_fit.json', 'w'), indent=1)
    print(json.dumps(r, indent=1))

    # picture: plain | LUT | fitted model, for each photo
    rows = []
    for p in photos:
        a = photo_pixels(p, 480); h, w, _ = a.shape; flat = a.reshape(-1, 3)
        t = apply_cube(flat, lut).reshape(h, w, 3)
        with torch.no_grad():
            m = F.model(torch.tensor(flat), P)[0].numpy().reshape(h, w, 3)
        rows.append(np.concatenate([a, np.ones((h, 6, 3)), t, np.ones((h, 6, 3)), m], 1))
    W = max(r_.shape[1] for r_ in rows)
    img = np.concatenate([np.pad(r_, ((0, 6), (0, W - r_.shape[1]), (0, 0)), constant_values=1) for r_ in rows], 0)
    Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8)).save('out/clasneg_fit_compare.jpg', quality=90)
