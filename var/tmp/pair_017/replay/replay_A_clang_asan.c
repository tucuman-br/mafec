#include <stdio.h>
#include <stdint.h>
#define f f_A
#line 1 "a.c"
int f(short x) { return (short)(x + 1) > x; }
#undef f
int main(void) {
  short in_x = (short)(32767LL);
  int r = f_A(in_x);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
