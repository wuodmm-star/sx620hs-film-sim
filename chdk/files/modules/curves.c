/*
 * Film filter for 12-bit CHDK cameras (written for the Canon SX620 HS, CHDK 1.6.1-6355).
 *
 * Drop-in replacement for CHDK's curves.flt: the stock module only understands
 * 10-bit RAW and garbles 12-bit pictures. This one keeps the same interface
 * (CHDK menu: Curve parameters -> Enable curve = Custom, Load curve profile = a
 * .FLM file in A/CHDK/CURVES) and, when the RAW frame is ready and before the
 * camera develops the JPEG, does per pixel:
 *     vignette (gain falling off towards the corners, in linear RAW)
 *     colour/tone curve (one 4096-entry table per Bayer position)
 *     grain (2x2 Bayer block shares one random value, amplitude by brightness)
 *
 * It only reads the profile file and changes the RAW buffer in memory: it never
 * writes files, settings or flash. Anything unexpected -> it does nothing.
 *
 * Profile file (.FLM), little endian, exactly FS_FILE_SIZE bytes:
 *     fs_header (32 bytes)
 *     unsigned short lut[4][4096]   Bayer position (y&1)*2+(x&1), values 0..4095
 *     unsigned short amp[64]        grain amplitude for output value v: amp[v>>6]
 *
 * version 1: tables map RAW value -> RAW value directly.
 * version 2: tables work on white-balanced values, so a film looks the same under any
 *     light: index u = (RAW - black) * gain / (2 * (white - black)) * 4095, gain = the
 *     camera's white balance gain of that colour for this shot (green = 1); the table
 *     output is on the same scale and is turned back into a RAW value. Grain is added
 *     on that scale too.
 */
#include "camera_info.h"
#include "conf.h"
#include "raw.h"
#include "clock.h"
#include "cache.h"
#include "curves.h"
#include "module_def.h"
#include "properties.h"

// The official CHDK 1.6.1-6355 core uses Conf version 3.6. The source tree this
// is built in added fields at the end of Conf (3.7); the fields used here
// (curve_file, curve_enable) are at the same offsets in both.
#undef CONF_VERSION
#define CONF_VERSION            {3,6}

#define FS_MAGIC        0x314D5346      // "FSM1"
#define FS_LUT_N        4096
#define FS_AMP_N        64
#define FS_FILE_SIZE    (32 + 4*FS_LUT_N*2 + FS_AMP_N*2)
#define FS_MAX_ROWPIX   8192

typedef struct {
    unsigned int   magic;
    unsigned short version;     // 1 or 2 (see above)
    unsigned short black;       // black level the tables were made for
    unsigned short white;       // 4095
    unsigned short vig;         // vignette: corner gain = (4096 - vig)/4096
    unsigned short grain_on;    // 0 = no grain
    unsigned short reserved[9];
} fs_header;

static unsigned char *fs_data = 0;          // whole file
static signed char   fs_noise[FS_MAX_ROWPIX/2];
static unsigned short fs_colgain[FS_MAX_ROWPIX/16 + 1];
static unsigned short fs_rowgain[FS_MAX_ROWPIX/16 + 1];
static unsigned int  fs_seed = 0x12345678;

static void fs_free(void)
{
    if (fs_data) free(fs_data);
    fs_data = 0;
}

static int fs_load(const char *name)
{
    FILE *fd;
    int n;
    unsigned i;
    fs_header *h;
    unsigned short *t;

    fs_free();
    if (!name || !*name) return 0;
    fs_data = malloc(FS_FILE_SIZE + 4);
    if (!fs_data) return 0;
    fd = fopen(name, "rb");
    if (!fd) { fs_free(); return 0; }
    n = fread(fs_data, 1, FS_FILE_SIZE + 4, fd);   // +4: detect a longer file
    fclose(fd);
    h = (fs_header *)fs_data;
    if (n != FS_FILE_SIZE || h->magic != FS_MAGIC || (h->version != 1 && h->version != 2)
        || h->white != 4095 || h->black > 1024 || h->vig > 2048) {
        fs_free();
        return 0;
    }
    t = (unsigned short *)(fs_data + 32);
    for (i = 0; i < 4*FS_LUT_N; i++) {
        if (t[i] > 4095) { fs_free(); return 0; }
    }
    for (i = 0; i < FS_AMP_N; i++) {
        if (t[4*FS_LUT_N + i] > 1024) { fs_free(); return 0; }
    }
    return 1;
}

static inline __attribute__((always_inline)) unsigned int fs_rand(void)
{
    unsigned int x = fs_seed;
    x ^= x << 13; x ^= x >> 17; x ^= x << 5;
    fs_seed = x;
    return x;
}

// v: 12-bit RAW value; g: vignette gain (4096 = 1); lut for this Bayer position
static inline __attribute__((always_inline)) unsigned int fs_pix(unsigned int v, unsigned int g, const unsigned short *lut,
                                  const unsigned short *amp, int noise, unsigned int black)
{
    int o;
    if (v > black) v = black + (((v - black) * g) >> 12);
    v = lut[v];
    o = (int)v + ((noise * (int)amp[v >> 6]) >> 8);
    if (o < 0) o = 0;
    if (o > 4095) o = 4095;
    return (unsigned int)o;
}

// version 2: same, on the white-balanced scale. mul: RAW step -> table index (Q12),
// inv: table value -> RAW step (Q12)
static inline __attribute__((always_inline)) unsigned int fs_pix2(unsigned int v, unsigned int g, const unsigned short *lut,
                                  const unsigned short *amp, int noise, unsigned int black,
                                  unsigned int mul, unsigned int inv)
{
    unsigned int u = 0, t;
    int o;
    if (v > black) {
        u = (((((v - black) * g) >> 12) * mul) >> 12);
        if (u > 4095) u = 4095;
    }
    t = lut[u];
    o = (int)t + ((noise * (int)amp[t >> 6]) >> 8);
    if (o < 0) o = 0;
    if (o > 4095) o = 4095;
    t = black + (((unsigned int)o * inv) >> 12);
    return t > 4095 ? 4095 : t;
}

#define FS_PROP_WB_ADJ  282     // SX620 HS (propset 10): white balance of the shot, as CHDK's DNG uses it

// white balance gains of this shot (Q12, green = 4096) -> per Bayer position mul / inv
static void fs_wb_scale(unsigned int black, unsigned int white, unsigned int *mul, unsigned int *inv)
{
    int wb[3] = { 0, 0, 0 };
    int gq[3];                              // R, G, B
    int k, range = (int)white - (int)black;
    get_property_case(FS_PROP_WB_ADJ, wb, sizeof(wb));
    // CHDK's DNG: AsShotNeutral R = 1/wb[1], G = 1/wb[0], B = 1/wb[2]  (gain = 1/neutral)
    gq[0] = 8192; gq[1] = 4096; gq[2] = 6349;            // fallback: daylight-ish 2.0 / 1 / 1.55
    if (wb[0] > 0 && wb[1] > 0 && wb[2] > 0) {
        int r = wb[1] * 4096 / wb[0], b = wb[2] * 4096 / wb[0];
        if (r >= 2048 && r <= 20480 && b >= 2048 && b <= 20480) { gq[0] = r; gq[2] = b; }
    }
    for (k = 0; k < 4; k++) {
        int c = (k == 0) ? 0 : (k == 3) ? 2 : 1;          // RGGB
        mul[k] = (unsigned int)(gq[c] * 4095 / (2 * range));
        inv[k] = (unsigned int)((2 * range * 4096 / 4095) * 4096 / gq[c]);
    }
}

static void fs_apply(void)
{
    fs_header *h;
    const unsigned short *lut, *amp, *lutA, *lutB;
    unsigned char *row, *s;
    unsigned int rows, rowpix, rowlen, black, vig, nblk, y, x, k, gy, cx, cy;
    unsigned int mul[4] = {0,0,0,0}, inv[4] = {0,0,0,0}, mA, mB, iA, iB;
    int grain, wbmode;

    if (!fs_data) return;
    if (camera_sensor.bits_per_pixel != 12) return;
    rows   = camera_sensor.raw_rows;
    rowpix = camera_sensor.raw_rowpix;
    rowlen = camera_sensor.raw_rowlen;
    if (rows < 2 || rowpix < 16 || rowpix > FS_MAX_ROWPIX || (rowpix & 3) || (rows & 1)
        || rowlen < rowpix*3/2) return;
    row = (unsigned char *)get_raw_image_addr();
    if (!row) return;

    h     = (fs_header *)fs_data;
    lut   = (const unsigned short *)(fs_data + 32);
    amp   = lut + 4*FS_LUT_N;
    black = h->black;
    vig   = h->vig;
    grain = h->grain_on;
    wbmode = (h->version == 2);
    if (wbmode) fs_wb_scale(black, h->white, mul, inv);
    fs_seed ^= get_tick_count();
    if (!fs_seed) fs_seed = 0x12345678;

    // column part of the vignette, one value per 16 pixels
    nblk = (rowpix + 15) >> 4;
    cx = rowpix >> 1;
    cy = rows >> 1;
    for (k = 0; k < nblk; k++) {
        int u = (int)(k*16 + 8) - (int)cx;          // -cx..cx
        unsigned int u2 = (unsigned int)((u * 4096 / (int)cx) * (u * 4096 / (int)cx)) >> 12;   // 0..4096
        fs_colgain[k] = (unsigned short)(4096 - ((vig * u2) >> 13));
    }

    for (y = 0; y < rows; y++, row += rowlen) {
        int v = (int)y - (int)cy;
        unsigned int v2 = (unsigned int)((v * 4096 / (int)cy) * (v * 4096 / (int)cy)) >> 12;
        gy = 4096 - ((vig * v2) >> 13);
        for (k = 0; k < nblk; k++) fs_rowgain[k] = (unsigned short)((fs_colgain[k] * gy) >> 12);

        if (!(y & 1)) {                                // new 2x2 block row: fresh grain
            for (k = 0; k < (rowpix >> 1); k += 2) {
                unsigned int r = fs_rand();
                fs_noise[k]   = grain ? (signed char)(((int)((r & 0xFF) + ((r >> 8) & 0xFF)) - 255) >> 1) : 0;
                fs_noise[k+1] = grain ? (signed char)(((int)(((r >> 16) & 0xFF) + (r >> 24)) - 255) >> 1) : 0;
            }
        }
        lutA = lut + ((y & 1) * 2) * FS_LUT_N;         // even x
        lutB = lutA + FS_LUT_N;                         // odd x
        if (wbmode) {
            mA = mul[(y & 1) * 2]; mB = mul[(y & 1) * 2 + 1];
            iA = inv[(y & 1) * 2]; iB = inv[(y & 1) * 2 + 1];
            s = row;
            for (x = 0; x < rowpix; x += 4, s += 6) {
                unsigned int g = fs_rowgain[x >> 4];
                int n0 = fs_noise[x >> 1];
                int n1 = fs_noise[(x >> 1) + 1];
                unsigned int p0 = ((unsigned int)s[1] << 4) | (s[0] >> 4);
                unsigned int p1 = ((unsigned int)(s[0] & 0x0F) << 8) | s[3];
                unsigned int p2 = ((unsigned int)s[2] << 4) | (s[5] >> 4);
                unsigned int p3 = ((unsigned int)(s[5] & 0x0F) << 8) | s[4];
                p0 = fs_pix2(p0, g, lutA, amp, n0, black, mA, iA);
                p1 = fs_pix2(p1, g, lutB, amp, n0, black, mB, iB);
                p2 = fs_pix2(p2, g, lutA, amp, n1, black, mA, iA);
                p3 = fs_pix2(p3, g, lutB, amp, n1, black, mB, iB);
                s[1] = (unsigned char)(p0 >> 4);
                s[0] = (unsigned char)(((p0 & 0x0F) << 4) | (p1 >> 8));
                s[3] = (unsigned char)(p1 & 0xFF);
                s[2] = (unsigned char)(p2 >> 4);
                s[5] = (unsigned char)(((p2 & 0x0F) << 4) | (p3 >> 8));
                s[4] = (unsigned char)(p3 & 0xFF);
            }
            continue;
        }

        s = row;
        for (x = 0; x < rowpix; x += 4, s += 6) {
            unsigned int g = fs_rowgain[x >> 4];
            int n0 = fs_noise[x >> 1];
            int n1 = fs_noise[(x >> 1) + 1];
            unsigned int p0 = ((unsigned int)s[1] << 4) | (s[0] >> 4);
            unsigned int p1 = ((unsigned int)(s[0] & 0x0F) << 8) | s[3];
            unsigned int p2 = ((unsigned int)s[2] << 4) | (s[5] >> 4);
            unsigned int p3 = ((unsigned int)(s[5] & 0x0F) << 8) | s[4];
            p0 = fs_pix(p0, g, lutA, amp, n0, black);
            p1 = fs_pix(p1, g, lutB, amp, n0, black);
            p2 = fs_pix(p2, g, lutA, amp, n1, black);
            p3 = fs_pix(p3, g, lutB, amp, n1, black);
            s[1] = (unsigned char)(p0 >> 4);
            s[0] = (unsigned char)(((p0 & 0x0F) << 4) | (p1 >> 8));
            s[3] = (unsigned char)(p1 & 0xFF);
            s[2] = (unsigned char)(p2 >> 4);
            s[5] = (unsigned char)(((p2 & 0x0F) << 4) | (p3 >> 8));
            s[4] = (unsigned char)(p3 & 0xFF);
        }
    }
    // RAW buffer may be accessed through the data cache (CHDK raw_cache option):
    // write everything back before the camera's image hardware reads it
    dcache_clean_all();
}

//-------------------------------------------------------------------
// interface used by the CHDK core (same as the stock curves module)

void curve_init_mode()
{
    if (conf.curve_enable == 1) fs_load(conf.curve_file);
    else fs_free();      // 0 = off; 2..4 (+1EV/+2EV/Auto DR) are 10-bit only: treated as off
}

void curve_set_mode(int value)
{
    if ((value >= 0) && (value <= 4)) conf.curve_enable = value;
    curve_init_mode();
}

void curve_set_file(const char *s)
{
    int l;
    if (s) {
        if (strncmp(s, "A/", 2) == 0) strncpy(conf.curve_file, s, 99);
        else {
            l = strlen(CURVE_DIR);
            strcpy(conf.curve_file, CURVE_DIR);
            conf.curve_file[l] = '/';
            strncpy(&conf.curve_file[l+1], s, 99-l-1);
        }
        conf.curve_file[99] = 0;
        curve_init_mode();
    }
}

void curve_apply()
{
    if (conf.curve_enable == 1) fs_apply();
}

// =========  MODULE INIT =================

int _module_can_unload()
{
    return conf.curve_enable == 0;
}

int _module_unloader()
{
    fs_free();
    return 0;
}

libcurves_sym _libcurves =
{
    {
         0, _module_unloader, _module_can_unload, 0, 0
    },

    curve_init_mode,
    curve_apply,
    curve_set_mode,
    curve_set_file
};

ModuleInfo _module_info =
{
    MODULEINFO_V1_MAGICNUM,
    sizeof(ModuleInfo),
    CURVES_VERSION,             // Module version

    ANY_CHDK_BRANCH, 0, OPT_ARCHITECTURE,
    ANY_PLATFORM_ALLOWED,

    (int32_t)"Film filter 12bit",
    MTYPE_EXTENSION,

    &_libcurves.base,

    CONF_VERSION,               // CONF version
    ANY_VERSION,                // CAM SCREEN version
    CAM_SENSOR_VERSION,         // CAM SENSOR version
    ANY_VERSION,                // CAM INFO version

    0,
};
