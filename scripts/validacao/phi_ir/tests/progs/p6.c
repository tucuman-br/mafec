#include <stdint.h>
static uint8_t g_a[3] = {1, 2, 3};
static uint8_t g_k = 1;
static int func_1(void) {
lbl_1:
    g_a[g_k & 3] = 7;
    if (g_k) goto lbl_1;
    return 0;
}
int main(void) { func_1(); return 0; }
