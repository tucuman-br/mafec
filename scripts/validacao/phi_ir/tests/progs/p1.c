#include <stdint.h>
static uint8_t g_1 = 1;
static uint8_t g_2 = 5;
static int func_1(uint8_t p_1) {
    uint8_t l_1 = 3;
lbl_1:
    if (g_1) { g_2 = g_2 + 1 + l_1 * 0; goto lbl_1; }
    return 0;
}
int main(void) { func_1(g_2); return 0; }
