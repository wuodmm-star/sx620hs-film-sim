/* Runs both wifisrv tasks in threads; the fake Canon state is driven by files:
   touch WIFI_ON -> Canon waits for a phone, rm WIFI_ON -> Canon leaves; touch STOP -> exit.
   Screen buffers are dumped to scr0.pgm / scr1.pgm whenever DUMP exists (then DUMP is removed). */
#include <pthread.h>
#include <stdio.h>
#include <unistd.h>
#include <string.h>
volatile int fake_state = 1, fake_ap = 0;
extern volatile int wifisrv_dbg[28];
extern unsigned char pc_scr[2][240 * 720];
void wifisrv_task(void);
void wifisrv_dns_task(void);
static void *run(void *x) { (void)x; wifisrv_task(); return 0; }
static void *run2(void *x) { (void)x; wifisrv_dns_task(); return 0; }
static void dump(const char *n, int i)
{
    FILE *f = fopen(n, "wb"); fprintf(f, "P5 720 240 255\n");
    for (int k = 0; k < 240 * 720; k++) { int c = pc_scr[i][k]; fputc(c == 2 ? 255 : c == 1 ? 0 : 128, f); }
    fclose(f);
}
int main(void)
{
    pthread_t t, t2;
    pthread_create(&t, 0, run, 0); pthread_create(&t2, 0, run2, 0);
    while (access("STOP", F_OK) != 0) {
        int on = access("WIFI_ON", F_OK) == 0;
        fake_state = on ? 6 : 1; fake_ap = on;
        if (access("DUMP", F_OK) == 0) { dump("scr0.pgm", 0); dump("scr1.pgm", 1); unlink("DUMP"); }
        usleep(100000);
    }
    printf("dbg:");
    for (int i = 0; i < 28; i++) printf(" %d", wifisrv_dbg[i]);
    printf("\n");
    return 0;
}
