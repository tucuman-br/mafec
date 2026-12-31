#include <stdint.h>
static volatile uint8_t g_v = 1;
static volatile uint8_t g_va[2] = {1, 1};
static int func_1(void) {
lbl_1:
    if (g_v) { if (g_va[0]) goto lbl_1; }
    return 0;
}
int main(void) { func_1(); return 0; }
