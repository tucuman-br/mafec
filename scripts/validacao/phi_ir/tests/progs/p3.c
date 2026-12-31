#include <stdint.h>
static uint8_t g_1 = 5;
static int func_1(void) {
lbl_1:
    if (g_1 > 3) goto lbl_1;
    return 0;
}
int main(void) { func_1(); return 0; }
