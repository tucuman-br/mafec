#include <stdint.h>
static uint8_t g_1 = 1;
static int func_1(void) {
    int i;
lbl_1:
    for (i = 0; i < 4; i++) { if (g_1 == 7) break; g_1 = (g_1 + 1) & 7; }
    if (g_1 < 8) goto lbl_1;
    return 0;
}
int main(void) { func_1(); return 0; }
