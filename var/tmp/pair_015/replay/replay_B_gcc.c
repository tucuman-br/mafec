#include <stdio.h>
#include <stdint.h>
#define f f_B
#line 1 "b.c"
int f(signed char x) { return (unsigned char)x >> 1; }
#undef f
int main(void) {
  signed char in_x = (signed char)(-128LL);
  int r = f_B(in_x);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
