#include <stdint.h>
static uint8_t g_1 = 1, g_2 = 9;
static int func_1(void) {
lbl_1:
    g_2 = g_2 / g_1;
    if (g_2 >= 0) goto lbl_1;
    return 0;
}
int main(void) { func_1(); return 0; }
