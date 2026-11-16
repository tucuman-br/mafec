#include <stdio.h>
#include <stdint.h>
#define f f_B
#line 1 "b.c"
int f(short x) { return 1; }
#undef f
int main(void) {
  short in_x = (short)(32767LL);
  int r = f_B(in_x);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
