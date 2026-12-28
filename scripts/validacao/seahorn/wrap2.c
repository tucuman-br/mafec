#include "seahorn/seahorn.h"
extern unsigned int __VERIFIER_nondet_uint(void);
int main(void) {
    unsigned int x = __VERIFIER_nondet_uint();
    unsigned int y = x + 1;
    sassert(y > x);
    return 0;
}
