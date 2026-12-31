#include <stdint.h>
static uint8_t g_1 = 1, g_2 = 0;
static int func_1(void) {
lbl_1:
    switch (g_1 & 3) {
    case 0: g_2 = 1; break;
    case 1: g_2 = 2; break;
    case 2: g_2 = 3; /* fallthrough */
    case 3: g_2 = g_2 + 4; break;
    }
    if (g_2 < 20) goto lbl_1;
    return 0;
}
int main(void) { func_1(); return 0; }
