#include <stdint.h>
static uint8_t g_1 = 1, g_2 = 3;
static int func_1(void) {
lbl_1:
    if (g_2 < 100) {
        if (g_1 & 1) g_2 = g_2 & 0x3F; else g_2 = (g_2 ^ 5) & 0x3F;
        goto lbl_1;
    }
    return 0;
}
int main(void) { func_1(); return 0; }
