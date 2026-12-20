#ifndef QR_H
#define QR_H
#define QR_MAX_SIZE 57          /* version 10 */
#define QR_MAX_CW   346
int qr_encode(const char *text, unsigned char *grid);
#endif
