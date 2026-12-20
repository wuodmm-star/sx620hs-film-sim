/* PC shim for wifisrv.c: Canon socket calls -> POSIX, Canon memory -> fake values,
   folder $SDROOT (default ./sd) -> SD card "A/", ports 80 -> 8081 and 53 -> 5353. */
#define _DEFAULT_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <time.h>
#include <errno.h>
#include <fcntl.h>
#include <dirent.h>
#include <sys/stat.h>
#include <sys/socket.h>
#include <sys/select.h>
#include <netinet/in.h>

extern volatile int fake_state;          /* Canon connection state */
extern volatile int fake_ap;             /* AP + DHCP flags */

static unsigned int pc_rd32(unsigned int a)
{
    switch (a) {
    case 0x6BD8: return 1;
    case 0x6BDC: return 0x10C3D0;
    case 0x10C3D0: return fake_state;
    case 0x10C3DC: return 1;
    case 0x6D04: case 0x6B98: return fake_ap;
    }
    return 0;
}
static unsigned char pc_rd8(unsigned int a)
{
    static const char s[] = "SX620HS-526_Canon0B";
    static const char pw[] = "10888966";
    if (a >= 0x1E2CF1 && a < 0x1E2CF1 + sizeof(s)) return s[a - 0x1E2CF1];
    if (a >= 0x1E2D12 && a < 0x1E2D12 + sizeof(pw)) return pw[a - 0x1E2D12];
    return 0;
}
#define RD32(a) pc_rd32((unsigned int)(a))
#define RD8(a)  pc_rd8((unsigned int)(a))

static long get_tick_count(void)
{
    struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000 + t.tv_nsec / 1000000;
}
static void msleep(long ms) { usleep(ms * 1000); }

/* ---- sockets.  Canon sockaddr: {0, family 1, port BE, ip} */
static void pc_sa(struct sockaddr_in *a, const unsigned char *sa)
{
    int port = sa[2] << 8 | sa[3];
    if (port == 80) port = 8081;
    if (port == 53) port = 5353;
    memset(a, 0, sizeof *a); a->sin_family = AF_INET;
    a->sin_port = htons(port); memcpy(&a->sin_addr, sa + 4, 4);
}
static int pc_socket(int f, int t, int p) { (void)f; (void)p; return socket(AF_INET, t == 2 ? SOCK_DGRAM : SOCK_STREAM, 0); }
static int pc_bind(int fd, unsigned char *sa, int len)
{
    struct sockaddr_in a; int one = 1; (void)len;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    pc_sa(&a, sa);
    return bind(fd, (struct sockaddr *)&a, sizeof a);
}
static int pc_accept(int fd, unsigned char *sa, int *len)
{
    struct sockaddr_in a; socklen_t l = sizeof a; int r = accept(fd, (struct sockaddr *)&a, &l);
    memset(sa, 0, 8); *len = 8; return r;
}
static struct sockaddr_in pc_peers[16]; static int pc_npeer;
static int pc_recvfrom(int fd, void *b, int n, int f, unsigned char *sa, int *len)
{
    struct sockaddr_in a; socklen_t l = sizeof a; int r = recvfrom(fd, b, n, f, (struct sockaddr *)&a, &l);
    int k = pc_npeer++ & 15; pc_peers[k] = a;            /* remember the real peer, hand back its index */
    memset(sa, 0, 8); sa[1] = 1; sa[7] = k; *len = 8; return r;
}
static int pc_sendto(int fd, const void *b, int n, int f, unsigned char *sa, int len)
{
    (void)len; return sendto(fd, b, n, f, (struct sockaddr *)&pc_peers[sa[7] & 15], sizeof(struct sockaddr_in));
}
static int pc_wait(int fd, int rw, int ms)
{
    fd_set s; struct timeval tv = { ms / 1000, (ms % 1000) * 1000 };
    FD_ZERO(&s); FD_SET(fd, &s);
    return select(fd + 1, rw == 'R' ? &s : 0, rw == 'W' ? &s : 0, 0, &tv);
}
static int pc_select(int nfds, unsigned int *rd, unsigned int *wr, unsigned int *ex, int *tv)
{
    fd_set s; struct timeval t = { tv[0], tv[1] }; int i, r;
    (void)wr; (void)ex;
    FD_ZERO(&s);
    for (i = 0; i < nfds; i++) if (rd[i >> 5] & (1u << (i & 31))) FD_SET(i, &s);
    r = select(nfds, &s, 0, 0, &t);
    for (i = 0; i < nfds; i++) if (!FD_ISSET(i, &s)) rd[i >> 5] &= ~(1u << (i & 31));
    return r;
}
static int *pc_errno(void) { return &errno; }

#define FW_SOCKET(a, b, c)     pc_socket(a, b, c)
#define FW_CLOSE(fd)           close(fd)
#define FW_BIND(fd, sa, l)     pc_bind(fd, sa, l)
#define FW_LISTEN(fd, b)       listen(fd, b)
#define FW_ACCEPT(fd, sa, l)   pc_accept(fd, sa, l)
#define FW_SEND(fd, p, n, f)   send(fd, p, n, MSG_NOSIGNAL)
#define FW_RECV(fd, p, n, f)   recv(fd, p, n, f)
#define FW_RECVFROM(fd, b, n, f, sa, l) pc_recvfrom(fd, b, n, f, sa, l)
#define FW_SENDTO(fd, b, n, f, sa, l)   pc_sendto(fd, b, n, f, sa, l)
#define FW_SHUTDOWN(fd, h)     shutdown(fd, (h) == 1 ? SHUT_WR : SHUT_RDWR)
#define FW_WAIT(fd, rw, ms)    pc_wait(fd, rw, ms)
#define FW_SELECT(n, r, w, e, t) pc_select(n, r, w, e, t)
#define FW_ERRNO()             pc_errno()

/* ---- files: "A/..." -> $SDROOT/... */
static const char *pc_path(const char *n)
{
    static char p[512]; const char *r = getenv("SDROOT");
    snprintf(p, sizeof p, "%s/%s", r ? r : "sd", n + 2);
    return p;
}
#define F_OPEN(n)        open(pc_path(n), O_RDONLY)
#define F_READ(f, b, n)  read(f, b, n)
#define F_STAT(n, s)     stat(pc_path(n), s)
#define F_CLOSE(f)       close(f)
#define opendir(n)       opendir(pc_path(n))

/* ---- screen: two 720x240 8-bit buffers, CHDK coords 360x240 with x doubled */
#define CAM_USES_ASPECT_CORRECTION 1
#define ASPECT_XCORRECTION(x) ((x) << 1)
#define COLOR_WHITE 2
#define COLOR_BLACK 1
#define COLOR_TRANSPARENT 0
static struct { int width, height, buffer_width; } camera_screen = { 360, 240, 720 };
unsigned char pc_scr[2][240 * 720];
int pc_restores;
#define SCREEN_BUF(i) (pc_scr[i])
static void draw_restore(void) { pc_restores++; }
