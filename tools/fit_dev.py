"""Measure how the SX620 HS turns RAW into its JPEG, from a CHDK DNG + the JPEG of the same shot
(film off, My Colors off).

Model (white-balanced camera RGB L, green clip = 1):
    jpeg = curve_c( M @ L )         M: 3x3, rows sum to 1;  curve_c: per-channel monotone tone curve
Samples: flat 8x8 blocks (half resolution) matched between DNG and JPEG; the JPEG's lens
distortion correction is measured from patch shifts (radial model).

usage: python -I fit_dev.py CRW_nnnn.DNG IMG_nnnn.JPG out.json
"""
import json, struct, sys
import numpy as np
import torch
from PIL import Image, ImageFilter


def load_dng(path):
    d = open(path, 'rb').read()

    def ifd(off):
        t = {}
        for i in range(struct.unpack('<H', d[off:off + 2])[0]):
            tag, typ, cnt, val = struct.unpack('<HHII', d[off + 2 + 12 * i:off + 14 + 12 * i])
            t[tag] = (typ, cnt, val)
        return t

    def vals(t, k, fmt):
        typ, cnt, val = t[k]
        n = struct.calcsize(fmt) * cnt
        return struct.unpack('<%d%s' % (cnt, fmt), d[val:val + n]) if n > 4 else (val,)

    i0 = ifd(struct.unpack('<I', d[4:8])[0]); sub = ifd(i0[0x14A][2])
    w, h = sub[0x100][2], sub[0x101][2]; off = sub[0x111][2]
    black = sub[0xC61A][2]; white = sub[0xC61D][2]
    top, left, bottom, right = vals(sub, 0xC68D, 'I')
    cx, cy = vals(sub, 0xC61F, 'I'); cw, ch = vals(sub, 0xC620, 'I')
    typ_, cnt_, val_ = i0[0xC628]; r = struct.unpack('<%di' % (2 * cnt_), d[val_:val_ + 8 * cnt_]); neutral = [r[i] / r[i + 1] for i in range(0, 6, 2)]
    b = np.frombuffer(d[off:off + w * h * 3 // 2], np.uint8).astype(np.uint16).reshape(-1, 3)
    px = np.empty(b.shape[0] * 2, np.uint16)
    px[0::2] = (b[:, 0] << 4) | (b[:, 1] >> 4)
    px[1::2] = ((b[:, 1] & 15) << 8) | b[:, 2]
    raw = px.reshape(h, w)[top:bottom, left:right].astype(np.float32)
    raw = (raw - black) / (white - black)
    H2, W2 = raw.shape[0] // 2, raw.shape[1] // 2
    q = raw[:2 * H2, :2 * W2].reshape(H2, 2, W2, 2)
    cam = np.stack([q[:, 0, :, 0], (q[:, 0, :, 1] + q[:, 1, :, 0]) / 2, q[:, 1, :, 1]], -1)   # RGGB
    gain = np.array([neutral[1] / neutral[0], 1.0, neutral[1] / neutral[2]])
    return cam, gain, (cx / 2, cy / 2, cw / 2, ch / 2)


def blur(a, r):
    k = np.arange(-int(3 * r) - 1, int(3 * r) + 2); g = np.exp(-k * k / (2 * r * r)); g /= g.sum()
    a = a.astype(np.float32); n = len(k) // 2
    p = np.pad(a, ((n, n), (0, 0)), mode='edge'); a = sum(g[i] * p[i:i + a.shape[0]] for i in range(len(k)))
    p = np.pad(a, ((0, 0), (n, n)), mode='edge'); a = sum(g[i] * p[:, i:i + a.shape[1]] for i in range(len(k)))
    return a


def maxf(a, n=9):
    h = n // 2; p = np.pad(a, h, mode='edge')
    m = p[:, :a.shape[1]].copy()
    for i in range(1, n): m = np.maximum(m, p[:, i:i + a.shape[1]])
    out = m[:a.shape[0]].copy()
    for i in range(1, n): out = np.maximum(out, m[i:i + a.shape[0]])
    return out


def phase_shift(A, B):
    """shift (dy, dx) that moves B onto A"""
    F = np.fft.fft2(A - A.mean()) * np.conj(np.fft.fft2(B - B.mean()))
    c = np.real(np.fft.ifft2(F / (np.abs(F) + 1e-9)))
    y, x = np.unravel_index(np.argmax(c), c.shape)
    n, m = c.shape
    return (y if y < n // 2 else y - n), (x if x < m // 2 else x - m), c.max()


def sample(img, ys, xs):
    """bilinear sample of HxWxC at float coords"""
    y0 = np.clip(np.floor(ys).astype(int), 0, img.shape[0] - 2); x0 = np.clip(np.floor(xs).astype(int), 0, img.shape[1] - 2)
    fy = (ys - y0)[..., None]; fx = (xs - x0)[..., None]
    return (img[y0, x0] * (1 - fy) * (1 - fx) + img[y0, x0 + 1] * (1 - fy) * fx
            + img[y0 + 1, x0] * fy * (1 - fx) + img[y0 + 1, x0 + 1] * fy * fx)


def srgb_dec(v):
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def pairs(dng, jpg, verbose=True):
    cam, gain, (cx, cy, cw, ch) = load_dng(dng)
    J = np.asarray(Image.open(jpg).convert('RGB').resize((int(cw), int(ch)), Image.BOX), np.float32) / 255
    Lc = np.log(np.maximum((cam * gain) @ [0.25, 0.5, 0.25], 1e-4))
    Lj = np.log(np.maximum(srgb_dec(J) @ [0.25, 0.5, 0.25], 1e-4))
    Lc, Lj = blur(Lc, 1.0), blur(Lj, 1.0)
    # patch shifts: JPEG (x, y) -> cam (x + cx + dx, y + cy + dy)
    from numpy.lib.stride_tricks import sliding_window_view as swv

    def ncc(A, B):           # best placement of A inside B: (q, dy, dx) from B's origin
        Wv = swv(B, A.shape)
        a = (A - A.mean()) / (A.std() + 1e-9)
        m = Wv.mean((2, 3)); sd = Wv.std((2, 3)) + 1e-9
        q = (np.einsum('ijkl,kl->ij', Wv, a) / a.size) / sd
        i, j = np.unravel_index(np.argmax(q), q.shape)
        return q[i, j], i, j
    Lc2 = Lc[:Lc.shape[0] // 2 * 2, :Lc.shape[1] // 2 * 2].reshape(Lc.shape[0] // 2, 2, Lc.shape[1] // 2, 2).mean((1, 3))
    Lj2 = Lj[:Lj.shape[0] // 2 * 2, :Lj.shape[1] // 2 * 2].reshape(Lj.shape[0] // 2, 2, Lj.shape[1] // 2, 2).mean((1, 3))
    P = 96; S = 44; pts = []
    for y0 in range(60, Lj.shape[0] - P - 60, 110):
        for x0 in range(60, Lj.shape[1] - P - 60, 130):
            A = Lj[y0:y0 + P, x0:x0 + P]
            if A.std() < 0.12: continue
            ys, xs = int(round(y0 + cy)), int(round(x0 + cx))
            if ys - S < 0 or xs - S < 0 or ys + P + S > Lc.shape[0] or xs + P + S > Lc.shape[1]: continue
            q, i, j = ncc(Lj2[y0 // 2:y0 // 2 + P // 2, x0 // 2:x0 // 2 + P // 2], Lc2[(ys - S) // 2:(ys + P + S) // 2, (xs - S) // 2:(xs + P + S) // 2])
            dy0, dx0 = 2 * i - S + ((ys - S) % 2), 2 * j - S + ((xs - S) % 2)
            yy0, xx0 = ys + dy0 - 3, xs + dx0 - 3
            if yy0 < 0 or xx0 < 0 or yy0 + P + 6 > Lc.shape[0] or xx0 + P + 6 > Lc.shape[1]: continue
            q, i, j = ncc(A, Lc[yy0:yy0 + P + 6, xx0:xx0 + P + 6])
            if q > 0.85: pts.append((x0 + P / 2, y0 + P / 2, (xx0 + j) - (x0 + cx), (yy0 + i) - (y0 + cy)))
    pts = np.array(pts)
    Wj, Hj = Lj.shape[1], Lj.shape[0]; ox, oy = Wj / 2, Hj / 2; R = np.hypot(Wj, Hj) / 2
    x, y = pts[:, 0] - ox, pts[:, 1] - oy; r2 = (x * x + y * y) / R ** 2
    n = len(pts); A_ = np.zeros((2 * n, 5)); t = np.concatenate([x + pts[:, 2], y + pts[:, 3]])
    A_[:n, 0], A_[:n, 1], A_[:n, 2], A_[:n, 3] = x, x * r2, x * r2 * r2, 1
    A_[n:, 0], A_[n:, 1], A_[n:, 2], A_[n:, 4] = y, y * r2, y * r2 * r2, 1
    keep = np.ones(n, bool)
    for _ in range(6):
        p, *_ = np.linalg.lstsq(np.concatenate([A_[:n][keep], A_[n:][keep]]), np.concatenate([t[:n][keep], t[n:][keep]]), rcond=None)
        e = np.hypot(A_[:n] @ p - t[:n], A_[n:] @ p - t[n:])
        keep = e < max(1.5, 3 * np.median(e[keep]))
    if verbose:
        print('geometry: %d patches, %d used, median error %.2f px; scale %.4f r2 %.4f r4 %.4f' % (n, keep.sum(), np.median(e[keep]), p[0], p[1], p[2]))
    # 8x8 flat blocks in the JPEG, matching cam position
    B_ = 8; Hb, Wb = Hj // B_, Wj // B_
    jb = J[:Hb * B_, :Wb * B_].reshape(Hb, B_, Wb, B_, 3); jm = jb.mean((1, 3)); js = jb.std((1, 3)).max(-1)
    yy, xx = np.mgrid[0:Hb, 0:Wb]
    px_, py_ = xx * B_ + B_ / 2 - 0.5 - ox, yy * B_ + B_ / 2 - 0.5 - oy
    rr = (px_ * px_ + py_ * py_) / R ** 2; f = p[0] + p[1] * rr + p[2] * rr * rr
    rx, ry = px_ * f + p[3] + ox + cx, py_ * f + p[4] + oy + cy
    camb = np.stack([blur(cam[..., k], 2.5) for k in range(3)], -1)
    cm = sample(camb, ry, rx)
    raw_max = sample(np.stack([maxf(cam[..., k]) for k in range(3)], -1), ry, rx).max(-1)
    ok = (np.sqrt(rr) < 0.7) & (js < 0.03) & (raw_max < 0.97) & (cm.min(-1) > 0.0008) & (jm.max(-1) < 0.985)
    if verbose: print('blocks: %d of %d usable' % (ok.sum(), ok.size))
    return (cm[ok] * gain).astype(np.float64), jm[ok].astype(np.float64), gain


# ------------------------------------------------------------------ model
NK = 12
KN = torch.linspace(0, 1, NK) ** 2 * 1.0     # knots in linear light (dense in the shadows)


def mono(p):          # p: (3, NK) -> monotone 0..~1 values at the knots
    return torch.cumsum(torch.nn.functional.softplus(p), 1) / NK


def curve(x, vals):   # x: (N,3) linear, vals (3, NK) at KN -> piecewise linear in sqrt domain
    s = torch.sqrt(torch.clamp(x, 0, 1.2))
    k = torch.sqrt(KN)
    pos = torch.clamp(s / k[-1] * (NK - 1), 0, NK - 1 - 1e-6)
    i = pos.floor().long(); f = pos - i
    out = []
    for c in range(3):
        v = vals[c]
        out.append(v[i[:, c]] * (1 - f[:, c]) + v[i[:, c] + 1] * f[:, c])
    return torch.stack(out, 1)


def develop(L, P):
    Mraw = P['M']
    M = Mraw - Mraw.sum(1, keepdim=True) / 3 + torch.eye(3) * 0 + 1 / 3   # rows sum to 1
    x = L @ M.T
    return curve(x, mono(P['c']) * P['w'])


def rgb_to_lab(rgb):
    import fit_film
    return fit_film.rgb_to_lab(rgb)


def fit_dev(cam, jpg, steps=3000):
    L = torch.tensor(cam); T = torch.tensor(jpg)
    M0 = torch.tensor([[1.6, -0.5, -0.1], [-0.2, 1.4, -0.2], [0.0, -0.5, 1.5]], dtype=torch.float64)
    P = {'M': M0.clone().requires_grad_(), 'c': torch.zeros(3, NK, dtype=torch.float64).requires_grad_(),
         'w': torch.ones(3, 1, dtype=torch.float64).requires_grad_()}
    opt = torch.optim.Adam(P.values(), lr=0.02)
    Tl = rgb_to_lab(T)
    for it in range(steps):
        opt.zero_grad()
        Y = develop(L, P)
        loss = torch.sqrt(((rgb_to_lab(torch.clamp(Y, 0, 1)) - Tl) ** 2).sum(1) + 1e-6).mean()
        loss.backward(); opt.step()
    return P, float(loss)


def dev_to_json(P):
    with torch.no_grad():
        M = P['M'] - P['M'].sum(1, keepdim=True) / 3 + 1 / 3
        return {'M': M.tolist(), 'knots_lin': KN.tolist(), 'curve': (mono(P['c']) * P['w']).tolist()}


def dev_from_json(j):
    M = torch.tensor(j['M'], dtype=torch.float64); C = torch.tensor(j['curve'], dtype=torch.float64)

    def f(L):
        return curve(L @ M.T, C)
    return f


if __name__ == '__main__':
    sys.path.insert(0, __file__.replace('\\', '/').rsplit('/', 1)[0])
    cam, jpg, gain = pairs(sys.argv[1], sys.argv[2])
    with torch.no_grad():
        base = float(torch.sqrt(((rgb_to_lab(torch.tensor(np.clip(cam ** (1 / 2.2), 0, 1))) - rgb_to_lab(torch.tensor(jpg))) ** 2).sum(1)).mean())
    P, loss = fit_dev(cam, jpg)
    j = dev_to_json(P); j['deltaE'] = round(loss, 2); j['deltaE_plain_gamma'] = round(base, 2); j['wb_gain'] = gain.tolist()
    json.dump(j, open(sys.argv[3], 'w'), indent=1)
    print('camera model: deltaE %.2f (plain gamma 2.2: %.2f)' % (loss, base))
    print('M =', np.round(np.array(j['M']), 3).tolist())
