#include <stdint.h>
static uint8_t g_a[3] = {1, 2, 3};
static uint8_t g_s = 1;
static int g_i;
static int func_1(void) {
lbl_1:
    for (g_i = 0; g_i < 3; g_i++) { g_a[g_i] = (g_a[g_i] ^ g_s) & 7; }
    if (g_a[0] < 8) goto lbl_1;
    return 0;
}
int main(void) { func_1(); return 0; }
