/*
 * Minimal QR code encoder for CHDK (byte mode, ECC level M, versions 1..10, up to 213 bytes).
 * No malloc, no floating point. qr_encode() fills a module grid; drawing is left to the caller.
 *
 *   unsigned char grid[QR_MAX_SIZE * QR_MAX_SIZE];
 *   int size = qr_encode("WIFI:T:WPA;S:cam;P:12345678;;", grid);   // 0 = too long
 *   module (x, y) is dark when grid[y * size + x] & 1
 */
#include "qr.h"

#define QR_MAX_VER   10

static const unsigned char ecc_per_block[QR_MAX_VER + 1] = { 0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26 };
static const unsigned char num_blocks[QR_MAX_VER + 1]    = { 0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5 };
static const unsigned short total_cw[QR_MAX_VER + 1]     = { 0, 26, 44, 70, 100, 134, 172, 196, 242, 292, 346 };
static const unsigned char align_pos[QR_MAX_VER + 1][3]  = { {0}, {0}, {6, 18}, {6, 22}, {6, 26}, {6, 30}, {6, 34},
                                                             {6, 22, 38}, {6, 24, 42}, {6, 26, 46}, {6, 28, 50} };

// grid bit 0 = dark, bit 1 = function module (not masked, not data)
static unsigned char *G;
static int N;

static void setf(int x, int y, int dark)
{
    G[y * N + x] = (unsigned char)((dark ? 1 : 0) | 2);
}

static void finder(int cx, int cy)
{
    int dx, dy;
    for (dy = -4; dy <= 4; dy++)
        for (dx = -4; dx <= 4; dx++) {
            int x = cx + dx, y = cy + dy, d;
            if (x < 0 || y < 0 || x >= N || y >= N) continue;
            d = dx < 0 ? -dx : dx; if ((dy < 0 ? -dy : dy) > d) d = dy < 0 ? -dy : dy;
            setf(x, y, d != 2 && d != 4);
        }
}

static void alignment(int cx, int cy)
{
    int dx, dy;
    for (dy = -2; dy <= 2; dy++)
        for (dx = -2; dx <= 2; dx++) {
            int d = dx < 0 ? -dx : dx; if ((dy < 0 ? -dy : dy) > d) d = dy < 0 ? -dy : dy;
            setf(cx + dx, cy + dy, d != 1);
        }
}

static void format_bits(int mask)
{
    int data = (0 << 3) | mask;              // ECC level M = 00
    int rem = data, i, bits;
    for (i = 0; i < 10; i++) rem = (rem << 1) ^ ((rem >> 9) * 0x537);
    bits = ((data << 10) | rem) ^ 0x5412;
    for (i = 0; i <= 5; i++) setf(8, i, (bits >> i) & 1);
    setf(8, 7, (bits >> 6) & 1);
    setf(8, 8, (bits >> 7) & 1);
    setf(7, 8, (bits >> 8) & 1);
    for (i = 9; i < 15; i++) setf(14 - i, 8, (bits >> i) & 1);
    for (i = 0; i < 8; i++) setf(N - 1 - i, 8, (bits >> i) & 1);
    for (i = 8; i < 15; i++) setf(8, N - 15 + i, (bits >> i) & 1);
    setf(8, N - 8, 1);                        // dark module
}

static void version_bits(int ver)
{
    int rem = ver, i, bits;
    if (ver < 7) return;
    for (i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >> 11) * 0x1F25);
    bits = (ver << 12) | rem;
    for (i = 0; i < 18; i++) {
        int b = (bits >> i) & 1, a = N - 11 + i % 3, c = i / 3;
        setf(a, c, b);
        setf(c, a, b);
    }
}

static void function_patterns(int ver)
{
    int i, j, n = 0;
    for (i = 0; i < N; i++) { setf(6, i, i % 2 == 0); setf(i, 6, i % 2 == 0); }
    finder(3, 3); finder(N - 4, 3); finder(3, N - 4);
    while (n < 3 && align_pos[ver][n]) n++;
    for (i = 0; i < n; i++)
        for (j = 0; j < n; j++) {
            if ((i == 0 && j == 0) || (i == 0 && j == n - 1) || (i == n - 1 && j == 0)) continue;
            alignment(align_pos[ver][i], align_pos[ver][j]);
        }
    format_bits(0);                           // reserve, real bits written later
    version_bits(ver);
}

// ---- Reed-Solomon over GF(256), polynomial 0x11D
static unsigned char gf_mul(unsigned char x, unsigned char y)
{
    int z = 0, i;
    for (i = 7; i >= 0; i--) {
        z = (z << 1) ^ ((z >> 7) * 0x11D);
        z ^= ((y >> i) & 1) * x;
    }
    return (unsigned char)z;
}

static void rs_divisor(int degree, unsigned char *res)
{
    int i, j;
    unsigned char root = 1;
    for (i = 0; i < degree; i++) res[i] = 0;
    res[degree - 1] = 1;
    for (i = 0; i < degree; i++) {
        for (j = 0; j < degree; j++) {
            res[j] = gf_mul(res[j], root);
            if (j + 1 < degree) res[j] ^= res[j + 1];
        }
        root = gf_mul(root, 0x02);
    }
}

static void rs_remainder(const unsigned char *data, int len, const unsigned char *div, int degree, unsigned char *res)
{
    int i, j;
    for (i = 0; i < degree; i++) res[i] = 0;
    for (i = 0; i < len; i++) {
        unsigned char f = data[i] ^ res[0];
        for (j = 0; j + 1 < degree; j++) res[j] = res[j + 1];
        res[degree - 1] = 0;
        for (j = 0; j < degree; j++) res[j] ^= gf_mul(div[j], f);
    }
}

static int mask_bit(int m, int x, int y)
{
    switch (m) {
    case 0: return (x + y) % 2 == 0;
    case 1: return y % 2 == 0;
    case 2: return x % 3 == 0;
    case 3: return (x + y) % 3 == 0;
    case 4: return (x / 3 + y / 2) % 2 == 0;
    case 5: return x * y % 2 + x * y % 3 == 0;
    case 6: return (x * y % 2 + x * y % 3) % 2 == 0;
    default: return ((x + y) % 2 + x * y % 3) % 2 == 0;
    }
}

static void apply_mask(int m)
{
    int x, y;
    for (y = 0; y < N; y++)
        for (x = 0; x < N; x++)
            if (!(G[y * N + x] & 2) && mask_bit(m, x, y)) G[y * N + x] ^= 1;
}

static long penalty(void)
{
    long p = 0;
    int x, y, dark = 0, run, color;
    for (y = 0; y < N; y++) {                 // runs of 5+ in rows and columns
        for (run = 0, color = -1, x = 0; x < N; x++) {
            int c = G[y * N + x] & 1;
            if (c == color) { run++; if (run == 5) p += 3; else if (run > 5) p++; }
            else { color = c; run = 1; }
        }
    }
    for (x = 0; x < N; x++) {
        for (run = 0, color = -1, y = 0; y < N; y++) {
            int c = G[y * N + x] & 1;
            if (c == color) { run++; if (run == 5) p += 3; else if (run > 5) p++; }
            else { color = c; run = 1; }
        }
    }
    for (y = 0; y + 1 < N; y++)               // 2x2 blocks
        for (x = 0; x + 1 < N; x++) {
            int c = G[y * N + x] & 1;
            if (c == (G[y * N + x + 1] & 1) && c == (G[(y + 1) * N + x] & 1) && c == (G[(y + 1) * N + x + 1] & 1)) p += 3;
        }
    for (y = 0; y < N; y++)                   // finder-like 1:1:3:1:1 patterns
        for (x = 0; x + 10 < N; x++) {
            static const unsigned char a[11] = { 1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0 }, b[11] = { 0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1 };
            int k, ma = 1, mb = 1, mc = 1, md = 1;
            for (k = 0; k < 11; k++) {
                int h = G[y * N + x + k] & 1, v = G[(x + k) * N + y] & 1;
                if (h != a[k]) ma = 0;
                if (h != b[k]) mb = 0;
                if (v != a[k]) mc = 0;
                if (v != b[k]) md = 0;
            }
            p += 40 * (ma + mb + mc + md);
        }
    for (y = 0; y < N * N; y++) dark += G[y] & 1;
    {
        int total = N * N, k = 0;
        while ((dark * 20 < (9 - k) * total) || (dark * 20 > (11 + k) * total)) k++;
        p += k * 10;
    }
    return p;
}

int qr_last_mask;

int qr_encode(const char *text, unsigned char *grid)
{
    static unsigned char data[QR_MAX_CW], all[QR_MAX_CW], div[32], ecc[32];
    int len = 0, ver, ncap = 0, bitlen, i, j, k, nb, eccl, dcw, shortlen, nshort, pos, best = 0;
    long bestp = -1;
    while (text[len]) len++;
    for (ver = 1; ver <= QR_MAX_VER; ver++) {
        ncap = total_cw[ver] - ecc_per_block[ver] * num_blocks[ver];      // data codewords
        if (4 + (ver < 10 ? 8 : 16) + 8 * len <= 8 * ncap) break;
    }
    if (ver > QR_MAX_VER) return 0;
    N = ver * 4 + 17; G = grid;
    for (i = 0; i < N * N; i++) G[i] = 0;

    // data bits: mode 0100, count, bytes, terminator, pad
    for (i = 0; i < ncap; i++) data[i] = 0;
    bitlen = 0;
#define PUT(v, n) do { int _b; for (_b = (n) - 1; _b >= 0; _b--, bitlen++) if (((v) >> _b) & 1) data[bitlen >> 3] |= 0x80 >> (bitlen & 7); } while (0)
    PUT(4, 4);
    PUT(len, ver < 10 ? 8 : 16);
    for (i = 0; i < len; i++) PUT((unsigned char)text[i], 8);
    k = 8 * ncap - bitlen; PUT(0, k < 4 ? k : 4);
    bitlen = (bitlen + 7) & ~7;
    for (i = bitlen >> 3, j = 0; i < ncap; i++, j ^= 1) data[i] = j ? 0x11 : 0xEC;
#undef PUT

    // split into blocks, add ECC, interleave
    nb = num_blocks[ver]; eccl = ecc_per_block[ver]; dcw = ncap;
    shortlen = dcw / nb; nshort = nb - dcw % nb;
    rs_divisor(eccl, div);
    pos = 0;
    for (i = 0; i <= shortlen; i++)                         // data codewords, column by column
        for (j = 0, k = 0; j < nb; k += shortlen + (j >= nshort ? 1 : 0), j++) {
            int bl = shortlen + (j >= nshort ? 1 : 0);
            if (i < bl) all[pos++] = data[k + i];
        }
    {
        static unsigned char eccall[5][32];
        for (j = 0, k = 0; j < nb; j++) {
            int bl = shortlen + (j >= nshort ? 1 : 0);
            rs_remainder(&data[k], bl, div, eccl, ecc);
            for (i = 0; i < eccl; i++) eccall[j][i] = ecc[i];
            k += bl;
        }
        for (i = 0; i < eccl; i++)
            for (j = 0; j < nb; j++) all[pos++] = eccall[j][i];
    }

    // place codewords in the zigzag
    function_patterns(ver);
    {
        int right, vert, bit = 0, total = pos * 8;
        for (right = N - 1; right >= 1; right -= 2) {
            if (right == 6) right = 5;
            for (vert = 0; vert < N; vert++)
                for (j = 0; j < 2; j++) {
                    int x = right - j, upward = ((right + 1) & 2) == 0;
                    int y = upward ? N - 1 - vert : vert;
                    if (!(G[y * N + x] & 2) && bit < total) {
                        if ((all[bit >> 3] >> (7 - (bit & 7))) & 1) G[y * N + x] |= 1;
                        bit++;
                    }
                }
        }
    }

    // choose the mask with the lowest penalty
    for (k = 0; k < 8; k++) {
        long p;
        apply_mask(k); format_bits(k);
        p = penalty();
        if (bestp < 0 || p < bestp) { bestp = p; best = k; }
        apply_mask(k);                                       // undo (XOR)
    }
    apply_mask(best); format_bits(best);
    qr_last_mask = best;
    return N;
}
