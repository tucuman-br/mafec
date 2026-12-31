#include <stdint.h>
static int32_t g_a[4] = {1,2,3,4};
static int32_t g_b = 9;
static int32_t g_1 = 0;
static int32_t g_c = 0;
static int func_1(void) {
    int32_t *p;
lbl_1:
    p = (g_1 > 3) ? &g_b : &g_a[2];
    *p = g_1 & 7;
    g_c = *p + 1;
    if (g_c < 100) goto lbl_1;
    return 0;
}
int main(void) { func_1(); return 0; }
