#include <stdio.h>
#include <stdint.h>
#define f f_B
#line 1 "b.c"
int f(signed char x, signed char y) { return x / y; }
#undef f
int main(void) {
  signed char in_x = (signed char)(-128LL);
  signed char in_y = (signed char)(0LL);
  int r = f_B(in_x, in_y);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
