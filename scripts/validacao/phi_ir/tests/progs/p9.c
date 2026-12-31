#include <stdint.h>
struct S { uint8_t a; uint8_t b; };
static struct S g_s = {1, 2};
static int func_1(void) {
    uint8_t *l_p = &g_s.b;
lbl_1:
    *l_p = (uint8_t)(*l_p & 0x0F);
    if (g_s.a) goto lbl_1;
    return 0;
}
int main(void) { func_1(); return 0; }
