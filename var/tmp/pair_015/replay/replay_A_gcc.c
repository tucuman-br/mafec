#include <stdio.h>
#include <stdint.h>
#define f f_A
#line 1 "a.c"
int f(signed char x) { return x >> 1; }
#undef f
int main(void) {
  signed char in_x = (signed char)(-128LL);
  int r = f_A(in_x);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
