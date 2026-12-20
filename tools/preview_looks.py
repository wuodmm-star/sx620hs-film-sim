"""preview sheet: every looks/*.CUB simulated exactly like the camera table (trilinear on the 10^3 grid)"""
import sys, numpy as np
from PIL import Image, ImageDraw
sys.path.insert(0, __file__.replace('\\', '/').rsplit('/', 1)[0])
import make_cubes as C, make_looks as L


def sim(words, rgb):
    Y, cb, cr = C.unpack(words); R = Y + 1.402 * cr; B = Y + 1.772 * cb; G = (Y - 0.299 * R - 0.114 * B) / 0.587
    node = np.stack([R, G, B], 1).reshape(10, 10, 10, 3)
    x = np.clip(rgb.reshape(-1, 3) * 510 / 64, 0, 8.999); i = np.floor(x).astype(int); f = x - i
    out = 0
    for db in (0, 1):
        for dg in (0, 1):
            for dr in (0, 1):
                w = (f[:, 0] if dr else 1 - f[:, 0]) * (f[:, 1] if dg else 1 - f[:, 1]) * (f[:, 2] if db else 1 - f[:, 2])
                out = out + w[:, None] * node[i[:, 2] + db, i[:, 1] + dg, i[:, 0] + dr]
    return np.clip(out / 510, 0, 1).reshape(rgb.shape)


if __name__ == '__main__':
    src, outp = sys.argv[1], sys.argv[2]
    A = np.asarray(Image.open(src).convert('RGB').resize((360, 270)), float) / 255
    tiles = [('PLAIN', A)] + [(n, sim(np.frombuffer(open('looks/%s.CUB' % n, 'rb').read()[4:], '<u4'), A)) for n, *_ in L.FILMS]
    cols = 6; rows = (len(tiles) + cols - 1) // cols
    canvas = Image.new('RGB', (cols * 366, rows * 290), 'white'); d = ImageDraw.Draw(canvas)
    for k, (n, t) in enumerate(tiles):
        x, y = (k % cols) * 366, (k // cols) * 290
        canvas.paste(Image.fromarray((t * 255).astype(np.uint8)), (x, y)); d.text((x + 4, y + 272), n, fill='black')
    canvas.save(outp, quality=88)
