#include <stdio.h>
#include <stdint.h>
#define f f_A
#line 1 "a.c"
int f(signed char x, signed char y) { return y == 0 ? 0 : x / y; }
#undef f
int main(void) {
  signed char in_x = (signed char)(-128LL);
  signed char in_y = (signed char)(0LL);
  int r = f_A(in_x, in_y);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
