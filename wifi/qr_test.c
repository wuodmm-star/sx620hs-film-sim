/* PC test: encode argv[1], write a PGM (4 px per module, 4-module quiet zone) to argv[2] */
#include <stdio.h>
#include "qr.h"

int main(int argc, char **argv)
{
    static unsigned char g[QR_MAX_SIZE * QR_MAX_SIZE];
    int n = qr_encode(argv[1], g), s = 6, q = 4, W, x, y;
    FILE *f;
    if (!n) { printf("too long\n"); return 1; }
    W = (n + 2 * q) * s;
    f = fopen(argv[2], "wb");
    fprintf(f, "P5 %d %d 255\n", W, W);
    for (y = 0; y < W; y++)
        for (x = 0; x < W; x++) {
            int mx = x / s - q, my = y / s - q;
            int dark = mx >= 0 && my >= 0 && mx < n && my < n && (g[my * n + mx] & 1);
            fputc(dark ? 0 : 255, f);
        }
    fclose(f);
    { extern int qr_last_mask; printf("%d %d\n", n, qr_last_mask); }
    return 0;
}
