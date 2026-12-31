#include <stdint.h>
static uint8_t g_1 = 2;
static uint8_t f2(uint8_t x) { if (x > 5) return x - 5; return x + 1; }
static int func_1(void) {
lbl_1:
    g_1 = f2(g_1);
    if (g_1 < 200) goto lbl_1;
    return 0;
}
int main(void) { func_1(); return 0; }
