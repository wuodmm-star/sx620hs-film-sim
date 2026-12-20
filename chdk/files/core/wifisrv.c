/*
 * wifisrv.c - SX620 HS 1.00B only.
 * Photo web page on Canon's own "connect to smartphone" access point, no app needed.
 * RAM only: reads Canon Wi-Fi state, never writes Canon memory, never writes a file.
 *
 * Idle: polls Canon's Wi-Fi state every 300 ms.
 * When Canon is waiting for a phone (state 6, AP + DHCP up):
 *   - shows two QR codes on the screen (join the Wi-Fi / open the page), drawn on both screen buffers
 *   - HTTP on ports 80 and 8080: photo grid (EXIF thumbnails), full JPEG view and download
 *   - DNS on port 53 answers every name with 192.168.0.1, and any other host name is redirected,
 *     so phones show the page by themselves after joining (captive portal)
 * As soon as the state changes: closes everything, frees memory, clears the QR codes.
 */
#ifdef WIFISRV_PC
#include "wifisrv_pc.h"          // PC test shim (POSIX sockets, fake Canon memory, folder as SD card)
#include "qr.h"
#include "page_html.h"
#else
#include "platform.h"
#include "stdlib.h"
#include "string.h"
#include "task.h"
#include "clock.h"
#include "camera_info.h"
#include "gui_draw.h"
#include "dirent.h"
#include "stdio.h"
#include "qr.h"
#include "page_html.h"
#endif

#if defined(CAMERA_sx620hs) || defined(WIFISRV_PC)

#ifndef WIFISRV_PC
// Canon firmware entry points (ROM 1.00B, checked by disassembly 12-21)
typedef int (*fw_fn)();
#define FW_SOCKET    ((fw_fn)0xFF4833D8)   // socket(1, 1 TCP | 2 UDP, 0)
#define FW_CLOSE     ((fw_fn)0xFF4833DC)   // close(fd)
#define FW_BIND      ((fw_fn)0xFF4833E8)   // bind(fd, sa8, 8)
#define FW_LISTEN    ((fw_fn)0xFF4833EC)   // listen(fd, backlog)
#define FW_ACCEPT    ((fw_fn)0xFF4833F0)   // accept(fd, sa8, &len)
#define FW_SEND      ((fw_fn)0xFF4833F4)   // send(fd, buf, n, 0)
#define FW_RECV      ((fw_fn)0xFF48341C)   // recv(fd, buf, n, 0)
#define FW_RECVFROM  ((fw_fn)0x006C1BB4)   // recvfrom(fd, buf, n, 0, sa8, &len)
#define FW_SENDTO    ((fw_fn)0x006C1DE8)   // sendto(fd, buf, n, 0, sa8, 8)
#define FW_SHUTDOWN  ((fw_fn)0x006C23A4)   // shutdown(fd, how)
#define FW_WAIT      ((fw_fn)0xFF5D1BD8)   // wait(fd, 'R'|'W', ms): 1 ready, 0 timeout, -1 error
#define FW_SELECT    ((fw_fn)0xFF2E93F0)   // select(nfds, rd[3], wr[3], ex[3], tv{sec,usec})
#define FW_ERRNO     ((fw_fn)0xFF0233E0)   // returns int *errno

#define RD32(a) (*(volatile unsigned int *)(a))
#define RD8(a)  (*(volatile unsigned char *)(a))

#define F_OPEN(n)        open(n, O_RDONLY, 0777)
#define F_READ(f, b, n)  read(f, b, n)
#define F_STAT(n, s)     stat(n, s)
#define F_CLOSE(f)       close(f)
extern char *bitmap_buffer[];
#define SCREEN_BUF(i)    ((unsigned char *)bitmap_buffer[i])
#endif

// Canon Wi-Fi globals (read only)
#define CW_INIT     0x6BD8      // 1 when the Wi-Fi service is initialised
#define CW_CTX      0x6BDC      // pointer to the connection context (0x10C3D0 seen)
#define CW_AP       0x6D04      // 1 while the access point is up
#define CW_DHCP     0x6B98      // 1 while the DHCP server is up
#define CW_UI_SSID  0x1E2CF1    // SSID shown on Canon's screen
#define CW_UI_PASS  0x1E2D12    // password shown on Canon's screen

#define MAX_PHOTOS  4000
#define MAX_DIRS    64
#define PAGE_SIZE   300
#define BUF_SIZE    65536

// diagnostics, readable over USB afterwards (symbol wifisrv_dbg)
volatile int wifisrv_dbg[28];
enum { D_MAGIC, D_PHASE, D_POLLS, D_LISTENS, D_LFD, D_BINDERR, D_ACCEPTS, D_SERVED,
       D_LASTRECV, D_LASTERR, D_ERRNO, D_CLOSES, D_STATE, D_SENDFAIL, D_LISTENERR, D_SOCKERR,
       D_QR, D_L80, D_DNSQ, D_DNSERR, D_PORTAL, D_THUMB, D_FULL, D_PHOTOS, D_NOMEM, D_FILEERR,
       D_DNSUP, D_404 };

static volatile int srv_active;          // listeners open: DNS task may run

static int wifi_ready(void)
{
    unsigned int ctx;
    if (RD32(CW_INIT) != 1) return 0;
    ctx = RD32(CW_CTX);
    if (ctx < 0x1000 || ctx > 0x3FFFFFF0 || (ctx & 3)) return 0;
    wifisrv_dbg[D_STATE] = RD32(ctx);
    return RD32(ctx) == 6 && RD32(ctx + 0x0C) == 1 && RD32(CW_AP) == 1 && RD32(CW_DHCP) == 1;
}

static int last_errno(void)
{
    int *e = (int *)FW_ERRNO();
    return e ? *e : -1;
}

// ---------------------------------------------------------------- small helpers
static int send_all(int fd, const char *p, int n)     // gives up after 5 s without progress
{
    int t0 = get_tick_count();
    while (n > 0) {
        int r;
        if (get_tick_count() - t0 > 5000) return -1;
        if (FW_WAIT(fd, 'W', 500) != 1) continue;
        // small pieces: "writable" only promises a little free buffer, and a bigger send would
        // block until the whole piece is queued - for a phone that has gone away, minutes
        r = FW_SEND(fd, p, n < 1460 ? n : 1460, 0);
        if (r <= 0) { wifisrv_dbg[D_SENDFAIL]++; wifisrv_dbg[D_ERRNO] = last_errno(); return -1; }
        p += r; n -= r; t0 = get_tick_count();
    }
    return 0;
}

static int send_str(int fd, const char *s) { return send_all(fd, s, strlen(s)); }

static int lower(int c) { return (c >= 'A' && c <= 'Z') ? c + 32 : c; }

static const char *find_header(const char *req, const char *name)   // name in lower case, with ':'
{
    const char *p = req;
    while ((p = strstr(p, "\r\n")) != 0) {
        int i = 0;
        p += 2;
        while (name[i] && lower(p[i]) == name[i]) i++;
        if (!name[i]) { p += i; while (*p == ' ') p++; return p; }
    }
    return 0;
}

static int parse_uint(const char *p, int *v)
{
    int n = 0, k = 0;
    while (*p >= '0' && *p <= '9' && k < 7) { n = n * 10 + (*p++ - '0'); k++; }
    *v = n;
    return k;
}

// ---------------------------------------------------------------- photo list
typedef struct { unsigned char dir; char name[13]; } photo_t;
static photo_t *photos;
static char (*dirs)[9];
static int n_photos, n_dirs;
static unsigned char *buf;               // BUF_SIZE work buffer (file reads, page building)

static int is_jpg(const char *n)                        // 8.3 name, safe characters only, ends in .JPG
{
    int l = strlen(n), i;
    if (l < 5 || l > 12 || n[l - 4] != '.' || lower(n[l - 3]) != 'j' || lower(n[l - 2]) != 'p' || lower(n[l - 1]) != 'g') return 0;
    for (i = 0; i < l; i++) {
        char c = n[i];
        if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' || c == '-' || c == '.')) return 0;
    }
    return 1;
}

static int photo_cmp(const void *a, const void *b)       // folder, then file name (IMG_0001 < IMG_0002)
{
    const photo_t *x = a, *y = b;
    if (x->dir != y->dir) return x->dir - y->dir;
    return strcmp(x->name, y->name);
}

static void scan_photos(void)
{
    DIR *d;
    struct dirent *e;
    int i, j;
    char path[32];
    n_photos = n_dirs = 0;
    if (!photos || !dirs) return;
    d = opendir("A/DCIM");
    if (!d) { wifisrv_dbg[D_FILEERR]++; return; }
    while ((e = readdir(d)) != 0 && n_dirs < MAX_DIRS) {
        const char *n = e->d_name;
        if (strlen(n) != 8 || n[0] < '1' || n[0] > '9' || n[1] < '0' || n[1] > '9' || n[2] < '0' || n[2] > '9') continue;
        strcpy(dirs[n_dirs++], n);
    }
    closedir(d);
    for (i = 1; i < n_dirs; i++)                         // sort folders by name (100..., 101...)
        for (j = i; j > 0 && strcmp(dirs[j - 1], dirs[j]) > 0; j--) {
            char t[9]; strcpy(t, dirs[j]); strcpy(dirs[j], dirs[j - 1]); strcpy(dirs[j - 1], t);
        }
    for (i = 0; i < n_dirs && n_photos < MAX_PHOTOS; i++) {
        sprintf(path, "A/DCIM/%s", dirs[i]);
        d = opendir(path);
        if (!d) { wifisrv_dbg[D_FILEERR]++; continue; }
        while ((e = readdir(d)) != 0 && n_photos < MAX_PHOTOS) {
            if (!is_jpg(e->d_name)) continue;
            photos[n_photos].dir = i;
            strcpy(photos[n_photos].name, e->d_name);
            n_photos++;
        }
        closedir(d);
    }
    if (n_photos > 1) qsort(photos, n_photos, sizeof(photo_t), photo_cmp);
    wifisrv_dbg[D_PHOTOS] = n_photos;
}

static int photo_path(int id, char *path)               // id counts from the newest photo
{
    int k = n_photos - 1 - id;
    if (id < 0 || k < 0) return 0;
    sprintf(path, "A/DCIM/%s/%s", dirs[photos[k].dir], photos[k].name);
    return 1;
}

// ---------------------------------------------------------------- HTTP answers
static const char hdr_close[] = "Cache-Control: no-store\r\nConnection: close\r\n\r\n";

static void send_404(int fd)
{
    wifisrv_dbg[D_404]++;
    send_str(fd, "HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
}

static void send_redirect(int fd)
{
    wifisrv_dbg[D_PORTAL]++;
    send_str(fd, "HTTP/1.1 302 Found\r\nLocation: http://192.168.0.1/\r\nContent-Length: 0\r\n");
    send_str(fd, hdr_close);
}

static void send_page(int fd, int start)
{
    int i, end, n = 0;
    char *b = (char *)buf;
    scan_photos();
    if (start < 0 || start >= n_photos) start = 0;
    end = start + PAGE_SIZE; if (end > n_photos) end = n_photos;
    if (send_str(fd, "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n") || send_str(fd, hdr_close)) return;
    if (send_all(fd, PAGE_A, sizeof(PAGE_A) - 1)) return;
    for (i = start; i < end; i++) {                      // file names, newest first
        char path[40];
        struct stat st;
        if (n > BUF_SIZE - 64) { if (send_all(fd, b, n)) return; n = 0; }
        photo_path(i, path);
        if (F_STAT(path, &st) != 0) st.st_mtime = 0;      // file time = camera clock when shot
        n += sprintf(b + n, "%s[\"%s\",%lu]", i > start ? "," : "", strrchr(path, '/') + 1, (unsigned long)st.st_mtime);
    }
    n += sprintf(b + n, "];var O=%d,T=%d;", start, n_photos);
    if (send_all(fd, b, n) || send_all(fd, PAGE_B, sizeof(PAGE_B) - 1)) return;
    wifisrv_dbg[D_SERVED]++;
}

static unsigned int rd16(const unsigned char *p, int le) { return le ? p[0] | p[1] << 8 : p[0] << 8 | p[1]; }
static unsigned int rd32b(const unsigned char *p, int le) { return le ? rd16(p, 1) | rd16(p + 2, 1) << 16 : rd16(p, 0) << 16 | rd16(p + 2, 0); }

static void send_thumb(int fd, int id)                  // the small JPEG inside the EXIF block
{
    char path[40], h[120];
    int f, got, L, le, tlen, n, i;
    unsigned int ifd0, ifd1, off = 0, len = 0;
    unsigned char *t;
    if (!photo_path(id, path)) { send_404(fd); return; }
    f = F_OPEN(path);
    if (f < 0) { wifisrv_dbg[D_FILEERR]++; send_404(fd); return; }
    got = F_READ(f, buf, BUF_SIZE);
    F_CLOSE(f);
    if (got < 20 || buf[0] != 0xFF || buf[1] != 0xD8 || buf[2] != 0xFF || buf[3] != 0xE1 || memcmp(buf + 6, "Exif\0\0", 6)) { send_404(fd); return; }
    L = rd16(buf + 4, 0);
    if (L + 4 > got) { send_404(fd); return; }
    t = buf + 12; tlen = L - 8;                          // TIFF block
    le = t[0] == 'I';
    ifd0 = rd32b(t + 4, le);
    if (ifd0 + 2 > (unsigned)tlen) { send_404(fd); return; }
    n = rd16(t + ifd0, le);
    if (ifd0 + 6 + 12 * n > (unsigned)tlen) { send_404(fd); return; }
    ifd1 = rd32b(t + ifd0 + 2 + 12 * n, le);
    if (ifd1 == 0 || ifd1 + 2 > (unsigned)tlen) { send_404(fd); return; }
    n = rd16(t + ifd1, le);
    if (ifd1 + 2 + 12 * n > (unsigned)tlen) { send_404(fd); return; }
    for (i = 0; i < n; i++) {
        const unsigned char *e = t + ifd1 + 2 + 12 * i;
        if (rd16(e, le) == 0x0201) off = rd32b(e + 8, le);
        if (rd16(e, le) == 0x0202) len = rd32b(e + 8, le);
    }
    if (!len || off + len > (unsigned)tlen || t[off] != 0xFF || t[off + 1] != 0xD8) { send_404(fd); return; }
    sprintf(h, "HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n", len);
    if (send_str(fd, h) || send_str(fd, "Cache-Control: max-age=600\r\nConnection: close\r\n\r\n")) return;
    if (send_all(fd, (char *)t + off, len) == 0) wifisrv_dbg[D_THUMB]++;
}

static void send_full(int fd, int id, int download)
{
    char path[40], h[200];
    int f, size, left;
    struct stat st;
    if (!photo_path(id, path)) { send_404(fd); return; }
    if (F_STAT(path, &st) != 0 || st.st_size == 0 || st.st_size > 0x7FFFFFFF) { send_404(fd); return; }
    size = st.st_size;
    f = F_OPEN(path);
    if (f < 0) { wifisrv_dbg[D_FILEERR]++; send_404(fd); return; }
    sprintf(h, "HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n"
               "Content-Disposition: %s; filename=\"%s\"\r\n", size, download ? "attachment" : "inline", strrchr(path, '/') + 1);
    if (send_str(fd, h) || send_str(fd, "Cache-Control: max-age=600\r\nConnection: close\r\n\r\n")) { F_CLOSE(f); return; }
    left = size;
    while (left > 0) {
        int r = F_READ(f, buf, left < 32768 ? left : 32768);
        if (r <= 0) { wifisrv_dbg[D_FILEERR]++; break; }
        if (send_all(fd, (char *)buf, r)) break;
        left -= r;
    }
    F_CLOSE(f);
    if (left == 0) wifisrv_dbg[D_FULL]++;
}

static char req[1536];

static void serve(int cfd)
{
    int got = 0, t0 = get_tick_count(), id;
    const char *host, *path;
    while (got < (int)sizeof(req) - 1 && get_tick_count() - t0 < 3000) {
        int r;
        if (FW_WAIT(cfd, 'R', 200) != 1) continue;
        r = FW_RECV(cfd, req + got, sizeof(req) - 1 - got, 0);
        if (r <= 0) break;
        got += r; req[got] = 0;
        if (strstr(req, "\r\n\r\n")) break;
    }
    req[got] = 0;
    wifisrv_dbg[D_LASTRECV] = got;
    if (got < 5 || (strncmp(req, "GET ", 4) && strncmp(req, "HEAD ", 5))) return;
    path = strchr(req, ' ') + 1;
    host = find_header(req, "host:");
    // any other host name: a phone's "is there internet?" check, or a page it remembers -> our page
#ifdef WIFISRV_PC
    if (host && (!strncmp(host, "127.", 4) || !strncmp(host, "172.", 4))) host = 0;   // PC test browser
#endif
    if (host && strncmp(host, "192.168.0.1", 11) != 0) { send_redirect(cfd); return; }
    if (!buf) { wifisrv_dbg[D_NOMEM]++; send_404(cfd); return; }
    if (path[0] == '/' && (path[1] == ' ' || path[1] == '?')) {
        int start = 0;
        if (!strncmp(path, "/?o=", 4)) parse_uint(path + 4, &start);
        send_page(cfd, start);
    } else if (path[0] == '/' && (path[1] == 't' || path[1] == 'p' || path[1] == 'd') && path[2] == '/' && parse_uint(path + 3, &id)) {
        if (!n_photos) scan_photos();
        if (path[1] == 't') send_thumb(cfd, id);
        else send_full(cfd, id, path[1] == 'd');
    } else {
        send_404(cfd);
    }
}

static int open_listener(int port)
{
    unsigned char sa[8] __attribute__((aligned(4)));
    int fd = FW_SOCKET(1, 1, 0);
    if (fd < 0) { wifisrv_dbg[D_SOCKERR]++; wifisrv_dbg[D_ERRNO] = last_errno(); return -1; }
    sa[0] = 0; sa[1] = 1; sa[2] = port >> 8; sa[3] = port & 0xFF;
    sa[4] = sa[5] = sa[6] = sa[7] = 0;                       // any address
    if (FW_BIND(fd, sa, 8) != 0) {
        wifisrv_dbg[D_BINDERR]++; wifisrv_dbg[D_ERRNO] = last_errno();
        FW_CLOSE(fd); return -1;
    }
    if (FW_LISTEN(fd, 6) < 0) {
        wifisrv_dbg[D_LISTENERR]++; wifisrv_dbg[D_ERRNO] = last_errno();
        FW_SHUTDOWN(fd, 2); FW_CLOSE(fd); return -1;
    }
    return fd;
}

static void close_listener(int *fd)
{
    if (*fd < 0) return;
    FW_SHUTDOWN(*fd, 2); FW_CLOSE(*fd); *fd = -1;
}

static void close_client(int cfd)
{
    FW_SHUTDOWN(cfd, 1);
    msleep(30);
    FW_CLOSE(cfd);
}

// ---------------------------------------------------------------- DNS: every name -> 192.168.0.1
static unsigned char dnsbuf[512];

static void dns_answer(int s)
{
    unsigned char peer[8] __attribute__((aligned(4)));
    int plen = 8, n, p, qtype, qclass, an;
    n = FW_RECVFROM(s, dnsbuf, sizeof(dnsbuf), 0, peer, &plen);
    if (n < 12 || (dnsbuf[2] & 0xF8) != 0 || dnsbuf[4] != 0 || dnsbuf[5] != 1) return;   // standard query, 1 question
    p = 12;
    while (p < n && dnsbuf[p] != 0) {
        if (dnsbuf[p] & 0xC0) return;                    // no compression in a question
        p += dnsbuf[p] + 1;
    }
    if (p + 5 > n) return;
    qtype = dnsbuf[p + 1] << 8 | dnsbuf[p + 2];
    qclass = dnsbuf[p + 3] << 8 | dnsbuf[p + 4];
    p += 5;                                              // end of question
    an = (qtype == 1 && qclass == 1);
    dnsbuf[2] = 0x84 | (dnsbuf[2] & 0x01);               // response, authoritative, copy RD
    dnsbuf[3] = 0x80;                                    // RA, no error
    dnsbuf[6] = 0; dnsbuf[7] = an;
    dnsbuf[8] = dnsbuf[9] = dnsbuf[10] = dnsbuf[11] = 0; // drop authority / additional (EDNS)
    if (an) {
        static const unsigned char a[16] = { 0xC0, 0x0C, 0, 1, 0, 1, 0, 0, 0, 10, 0, 4, 192, 168, 0, 1 };
        memcpy(dnsbuf + p, a, 16); p += 16;
    }
    if (FW_SENDTO(s, dnsbuf, p, 0, peer, 8) > 0) wifisrv_dbg[D_DNSQ]++;
    else wifisrv_dbg[D_DNSERR]++;
}

void wifisrv_dns_task(void)
{
    int s = -1, retry = 0;
    while (1) {
        if (!srv_active) {
            if (s >= 0) { FW_CLOSE(s); s = -1; wifisrv_dbg[D_DNSUP] = 0; }
            retry = 0;
            msleep(300);
            continue;
        }
        if (s < 0) {
            unsigned char sa[8] __attribute__((aligned(4))) = { 0, 1, 0, 53, 0, 0, 0, 0 };
            if (retry > 0) { retry--; msleep(300); continue; }
            s = FW_SOCKET(1, 2, 0);
            if (s >= 0 && FW_BIND(s, sa, 8) != 0) { FW_CLOSE(s); s = -1; }
            if (s < 0) { wifisrv_dbg[D_DNSERR]++; retry = 15; continue; }
            wifisrv_dbg[D_DNSUP] = 1;
        }
        if (FW_WAIT(s, 'R', 300) == 1) dns_answer(s);
    }
}

// ---------------------------------------------------------------- QR codes on the screen
// big left: join Canon's access point (WIFI:T:WPA;S:..;P:..;;), small right: open the page.
// Drawn straight into both screen buffers: Canon's Wi-Fi screen keeps swapping them.
static unsigned char qr_wifi[QR_MAX_SIZE * QR_MAX_SIZE], qr_url[QR_MAX_SIZE * QR_MAX_SIZE];
static int n_wifi, n_url, qr_shown, qr_x0, qr_y0, qr_x1, qr_y1;
static char qr_ssid[40], qr_text[240];
static const char url_text[] = "http://192.168.0.1/";

static int qr_escape(char *d, const char *s)            // escape \ ; , : " for the Wi-Fi QR format
{
    int n = 0;
    while (*s) {
        if (*s == '\\' || *s == ';' || *s == ',' || *s == ':' || *s == '"') d[n++] = '\\';
        d[n++] = *s++;
    }
    d[n] = 0;
    return n;
}

static int qr_build(void)                               // 1 = codes ready
{
    char ssid[40], pass[70], e1[80], e2[140];
    int ls, lp, i;
    for (ls = 0; ls < 33 && RD8(CW_UI_SSID + ls); ls++) ssid[ls] = RD8(CW_UI_SSID + ls);
    ssid[ls] = 0;
    for (lp = 0; lp < 64 && RD8(CW_UI_PASS + lp); lp++) pass[lp] = RD8(CW_UI_PASS + lp);
    pass[lp] = 0;
    if (ls < 1 || ls > 32 || lp < 8 || lp > 63) return 0;   // no password = refuse (open network)
    for (i = 0; i < ls; i++) if (ssid[i] < 32 || ssid[i] > 126) return 0;
    for (i = 0; i < lp; i++) if (pass[i] < 32 || pass[i] > 126) return 0;
    if (n_wifi && strcmp(ssid, qr_ssid) == 0) return 1;     // unchanged
    qr_escape(e1, ssid); qr_escape(e2, pass);
    sprintf(qr_text, "WIFI:T:WPA;S:%s;P:%s;;", e1, e2);
    n_wifi = qr_encode(qr_text, qr_wifi);
    if (!n_url) n_url = qr_encode(url_text, qr_url);
    strcpy(qr_ssid, ssid);
    return n_wifi && n_url;
}

static void scr_rect(int x1, int y1, int x2, int y2, unsigned char c)   // CHDK coords, both buffers
{
    int x, y, bw = camera_screen.buffer_width;
    unsigned char *b0 = SCREEN_BUF(0), *b1 = SCREEN_BUF(1);
    if (x1 < 0) x1 = 0;
    if (y1 < 0) y1 = 0;
    if (x2 >= camera_screen.width) x2 = camera_screen.width - 1;
    if (y2 >= camera_screen.height) y2 = camera_screen.height - 1;
    for (y = y1; y <= y2; y++) {
        int o = y * bw + ASPECT_XCORRECTION(x1);
        for (x = x1; x <= x2; x++, o += ASPECT_XCORRECTION(1)) {
            b0[o] = c; b1[o] = c;
#if CAM_USES_ASPECT_CORRECTION
            b0[o + 1] = c; b1[o + 1] = c;
#endif
        }
    }
}

static void qr_draw_one(const unsigned char *g, int n, int x0, int y0, int s, unsigned char w, unsigned char b)
{
    int x, y, q = 3 * s;
    // quiet zone as four strips, then every module in its final colour: no pixel changes twice
    scr_rect(x0 - q, y0 - q, x0 + n * s + q - 1, y0 - 1, w);
    scr_rect(x0 - q, y0 + n * s, x0 + n * s + q - 1, y0 + n * s + q - 1, w);
    scr_rect(x0 - q, y0, x0 - 1, y0 + n * s - 1, w);
    scr_rect(x0 + n * s, y0, x0 + n * s + q - 1, y0 + n * s - 1, w);
    for (y = 0; y < n; y++)
        for (x = 0; x < n; x++)
            scr_rect(x0 + x * s, y0 + y * s, x0 + x * s + s - 1, y0 + y * s + s - 1, (g[y * n + x] & 1) ? b : w);
}

static void digit(int d, int x0, int y0, int s, unsigned char w, unsigned char b)   // 3x5 digit 1 or 2
{
    static const unsigned char f[2][5] = { { 2, 6, 2, 2, 7 }, { 6, 1, 2, 4, 7 } };
    int x, y;
    for (y = -1; y < 6; y++)
        for (x = -1; x < 4; x++) {
            int on = y >= 0 && y < 5 && x >= 0 && x < 3 && ((f[d - 1][y] >> (2 - x)) & 1);
            scr_rect(x0 + x * s, y0 + y * s, x0 + x * s + s - 1, y0 + y * s + s - 1, on ? b : w);
        }
}

static void qr_draw(void)
{
    int W = camera_screen.width, H = camera_screen.height;
    int s1 = 4, s2 = 3, gap = 8, w1, w2, x1, x2, top, ds = 3;
    unsigned char w = COLOR_WHITE, b = COLOR_BLACK;
    while (s1 > 2 && (n_wifi + 6) * s1 + (n_url + 6) * s2 + gap > W) s1--;
    w1 = (n_wifi + 6) * s1; w2 = (n_url + 6) * s2;
    x1 = (W - w1 - w2 - gap) / 2; x2 = x1 + w1 + gap;
    top = (H - w1 - 7 * ds - 4) / 2; if (top < 1) top = 1;
    qr_draw_one(qr_wifi, n_wifi, x1 + 3 * s1, top + 3 * s1, s1, w, b);
    qr_draw_one(qr_url, n_url, x2 + 3 * s2, top + 3 * s2, s2, w, b);
    digit(1, x1 + w1 / 2 - ds, top + w1 + 4 + ds, ds, w, b);
    digit(2, x2 + w2 / 2 - ds, top + w2 + 4 + ds, ds, w, b);
    qr_x0 = x1; qr_y0 = top; qr_x1 = x2 + w2; qr_y1 = top + w1 + 4 + 7 * ds;
    qr_shown = 1;
}

static void qr_hide(void)
{
    if (!qr_shown) return;
    qr_shown = 0;
    scr_rect(qr_x0, qr_y0, qr_x1, qr_y1, COLOR_TRANSPARENT);
    draw_restore();
}

// ---------------------------------------------------------------- main task
static void mem_get(void)
{
    if (!buf) buf = malloc(BUF_SIZE);
    if (!photos) photos = malloc(MAX_PHOTOS * sizeof(photo_t));
    if (!dirs) dirs = malloc(MAX_DIRS * 9);
    if (!buf || !photos || !dirs) wifisrv_dbg[D_NOMEM]++;
    n_photos = 0;
}

static void mem_free(void)
{
    if (buf) free(buf);
    if (photos) free(photos);
    if (dirs) free(dirs);
    buf = 0; photos = 0; dirs = 0; n_photos = 0;
}

#define NPEND 8
static int pend[NPEND], pend_t[NPEND];

static void close_pending(void)
{
    int k;
    for (k = 0; k < NPEND; k++) if (pend[k] >= 0) { FW_CLOSE(pend[k]); pend[k] = -1; }
}

void wifisrv_task(void)
{
    int stable = 0, l80 = -1, l8080 = -1, retry = 0, last_draw = 0, k;
    for (k = 0; k < NPEND; k++) pend[k] = -1;
    wifisrv_dbg[D_MAGIC] = 0x57534232;                       // "WSB2"
    while (1) {
        int ready = wifi_ready();
        wifisrv_dbg[D_POLLS]++;
        stable = ready ? stable + 1 : 0;
        if (ready && stable >= 2 && get_tick_count() - last_draw > 300) {
            if (qr_build()) { qr_draw(); wifisrv_dbg[D_QR] = n_wifi * 100 + n_url; }
            last_draw = get_tick_count();
        } else if (!ready) {
            qr_hide();
        }
        if (!srv_active) {
            wifisrv_dbg[D_PHASE] = 0;
            if (retry > 0) retry--;
            if (stable >= 3 && retry == 0) {
                mem_get();
                l8080 = open_listener(8080);
                l80 = open_listener(80);                     // may be taken: then 8080 only
                wifisrv_dbg[D_L80] = l80 >= 0;
                if (l8080 >= 0 || l80 >= 0) { srv_active = 1; wifisrv_dbg[D_LISTENS]++; wifisrv_dbg[D_LFD] = l8080; }
                else { mem_free(); retry = 15; }             // try again in about 5 s
            }
            msleep(300);
            continue;
        }
        // serving
        wifisrv_dbg[D_PHASE] = 1;
        if (!ready) {
            srv_active = 0;
            close_listener(&l80); close_listener(&l8080);
            close_pending();
            mem_free();
            wifisrv_dbg[D_CLOSES]++;
            msleep(400);                                     // let the DNS task close its socket
            continue;
        }
        {
            // accepted connections wait in pend[] until their request arrives: browsers open spare
            // connections that send nothing for a while, and one of those must not block the others
            unsigned int rd[3] = { 0, 0, 0 };
            int tv[2] = { 0, 300000 }, maxfd = -1, r, k, now;
#define ADDFD(f) do { if ((f) >= 0 && (f) < 80) { rd[(f) >> 5] |= 1u << ((f) & 31); if ((f) > maxfd) maxfd = (f); } } while (0)
#define HASFD(f) ((f) >= 0 && (f) < 80 && (rd[(f) >> 5] & (1u << ((f) & 31))))
            ADDFD(l80); ADDFD(l8080);
            for (k = 0; k < NPEND; k++) ADDFD(pend[k]);
            if (maxfd < 0) { msleep(300); continue; }
            r = FW_SELECT(maxfd + 1, rd, 0, 0, tv);
            now = get_tick_count();
            if (r > 0) {
                for (k = 0; k < 2; k++) {                    // new connections -> pend[]
                    unsigned char peer[8] __attribute__((aligned(4)));
                    int len = 8, cfd, lfd = k ? l8080 : l80, slot, old = 0;
                    if (!HASFD(lfd)) continue;
                    cfd = FW_ACCEPT(lfd, peer, &len);
                    if (cfd < 0) { wifisrv_dbg[D_LASTERR] = last_errno(); continue; }
                    wifisrv_dbg[D_ACCEPTS]++;
                    if (cfd >= 80) { FW_CLOSE(cfd); continue; }
                    for (slot = 0; slot < NPEND && pend[slot] >= 0; slot++)
                        if (pend_t[slot] < pend_t[old]) old = slot;
                    if (slot == NPEND) { FW_CLOSE(pend[old]); slot = old; }   // full: drop the oldest idle one
                    pend[slot] = cfd; pend_t[slot] = now;
                }
                for (k = 0; k < NPEND; k++) {                // requests that have arrived
                    int cfd = pend[k];
                    if (!HASFD(cfd)) continue;
                    pend[k] = -1;
                    wifisrv_dbg[D_PHASE] = 2;
                    serve(cfd);
                    close_client(cfd);
                }
            }
            for (k = 0; k < NPEND; k++)                      // idle for 8 s: close
                if (pend[k] >= 0 && now - pend_t[k] > 8000) { FW_CLOSE(pend[k]); pend[k] = -1; }
#undef ADDFD
#undef HASFD
        }
    }
}

void wifisrv_start(void)
{
#ifndef WIFISRV_PC
    CreateTask("WifiSrv", 0x19, 0x1400, wifisrv_task);
    CreateTask("WifiDns", 0x19, 0x800, wifisrv_dns_task);
#endif
}

#else
void wifisrv_start(void) {}
#endif
