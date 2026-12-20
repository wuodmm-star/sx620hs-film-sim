"""Fit a film look from example image pairs (plain version -> film version of the same shot).

Model (what the camera can reproduce):
  * one monotone tone curve per colour channel (R, G, B), on the picture's 0..1 scale;
    these become the RAW tables of the .FLM file;
  * a saturation factor (-> Canon "custom colour" saturation step for the live view).
The fit minimises the colour difference (CIELAB distance, ~perceptual) between the plain
image put through the model and the film image. Gradient descent with PyTorch.

usage:
  python -I fit_film.py out.json plain1.jpg film1.jpg [plain2.jpg film2.jpg ...]
  python -I fit_film.py --selftest
"""
import json, sys
import numpy as np
import torch
from PIL import Image

NK = 9
KNOTS = torch.linspace(0, 1, NK, dtype=torch.float64)


# ---------- colour ----------
def rgb_to_lab(rgb):
    c = rgb.clamp(0, 1)
    lin = torch.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    M = torch.tensor([[0.4124, 0.3576, 0.1805], [0.2126, 0.7152, 0.0722], [0.0193, 0.1192, 0.9505]], dtype=rgb.dtype)
    xyz = lin @ M.T / torch.tensor([0.9505, 1.0, 1.089], dtype=rgb.dtype)
    f = torch.where(xyz > 0.008856, (xyz + 1e-12) ** (1 / 3), 7.787 * xyz + 16 / 116)
    return torch.stack([116 * f[:, 1] - 16, 500 * (f[:, 0] - f[:, 1]), 200 * (f[:, 1] - f[:, 2])], 1)


# ---------- model ----------
def knot_values(p):
    """p: NK numbers per channel -> monotone knot values. p[0] = black lift, p[1:] = log steps
    (softmax keeps them positive and summing to the white level)."""
    lift = 0.15 * torch.sigmoid(p[0])
    white = 1.0 - 0.15 * torch.sigmoid(p[1])
    steps = torch.softmax(p[2:], 0)                   # NK-1 positive steps summing to 1
    y = torch.cat([torch.zeros(1, dtype=p.dtype), torch.cumsum(steps, 0)])
    return lift + y * (white - lift)


def interp(x, ky):
    pos = x.clamp(0, 1) * (NK - 1)
    i = pos.floor().clamp(max=NK - 2).long()
    t = pos - i
    return ky[i] * (1 - t) + ky[i + 1] * t


def model(rgb, P):
    out = torch.stack([interp(rgb[:, c], knot_values(P[c])) for c in range(3)], 1)
    lum = out @ torch.tensor([0.299, 0.587, 0.114], dtype=rgb.dtype)
    s = 0.4 + 1.2 * torch.sigmoid(P[3, 0])            # saturation 0.4 .. 1.6
    return (lum[:, None] + (out - lum[:, None]) * s).clamp(0, 1), s


def init_P():
    P = torch.zeros(4, NK + 1, dtype=torch.float64)
    P[:3, 0] = -6; P[:3, 1] = -6                       # no lift, full white
    P[3, 0] = 0.0                                      # s = 1.0
    return P


def fit(src, dst, steps=1500):
    src = torch.tensor(src); lab_t = rgb_to_lab(torch.tensor(dst))
    P = init_P().requires_grad_(True)
    opt = torch.optim.Adam([P], lr=0.03)
    for k in range(steps):
        out, s = model(src, P)
        d = rgb_to_lab(out) - lab_t
        loss = torch.sqrt((d * d).sum(1) + 1e-6).mean()
        smooth = sum(((knot_values(P[c])[2:] - 2 * knot_values(P[c])[1:-1] + knot_values(P[c])[:-2]) ** 2).sum() for c in range(3))
        opt.zero_grad(); (loss + 20 * smooth).backward(); opt.step()
    return P.detach(), float(loss)


# ---------- data ----------
def load_pair(a, b, n=40000, size=600, seed=0):
    A = Image.open(a).convert('RGB'); B = Image.open(b).convert('RGB')
    w = size; h = int(size * A.height / A.width)
    A = np.asarray(A.resize((w, h), Image.BILINEAR), float) / 255
    B = np.asarray(B.resize((w, h), Image.BILINEAR), float) / 255
    A = A.reshape(-1, 3); B = B.reshape(-1, 3)
    keep = (A.max(1) < 0.99) & (B.max(1) < 0.99)       # skip clipped pixels
    A, B = A[keep], B[keep]
    i = np.random.default_rng(seed).choice(len(A), min(n, len(A)), replace=False)
    return A[i], B[i]


def report(P):
    curves = {ch: [round(float(v), 4) for v in knot_values(P[c])] for c, ch in enumerate('RGB')}
    s = float(0.4 + 1.2 * torch.sigmoid(P[3, 0]))
    step = int(np.clip(np.round((s - 1) / 0.12), -2, 2))
    return {'knots': [round(float(k), 4) for k in KNOTS], 'curves': curves,
            'saturation': round(s, 3), 'canon_sat_step': step}


def selftest():
    g = torch.Generator().manual_seed(1)
    src = torch.rand(20000, 3, generator=g, dtype=torch.float64)
    T = init_P(); T[0, 0] = -1.5; T[2, 4] = 0.8; T[1, 7] = -0.5; T[3, 0] = -0.8
    with torch.no_grad():
        dst, s = model(src, T)
    P, f = fit(src.numpy(), dst.numpy(), 1500)
    with torch.no_grad():
        err = (model(src, P)[0] - dst).abs().mean().item()
    print('selftest: mean abs error %.4f  loss(deltaE) %.3f  sat true %.3f fit %s' % (err, f, s.item(), report(P)['saturation']))
    assert err < 0.01


if __name__ == '__main__':
    if sys.argv[1] == '--selftest':
        selftest(); sys.exit()
    out = sys.argv[1]; files = sys.argv[2:]
    S, D = [], []
    for k in range(0, len(files), 2):
        a, b = load_pair(files[k], files[k + 1], seed=k)
        S.append(a); D.append(b)
    S = np.concatenate(S); D = np.concatenate(D)
    base = float(torch.sqrt(((rgb_to_lab(torch.tensor(S)) - rgb_to_lab(torch.tensor(D))) ** 2).sum(1)).mean())
    P, f = fit(S, D)
    r = report(P); r['deltaE_before'] = round(base, 2); r['deltaE_after'] = round(f, 2); r['pairs'] = len(files) // 2
    json.dump(r, open(out, 'w'), indent=1)
    print(json.dumps(r, indent=1))
