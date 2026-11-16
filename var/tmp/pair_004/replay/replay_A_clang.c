#include <stdio.h>
#include <stdint.h>
#define f f_A
#line 1 "a.c"
int f(int x) { return x + 1 > x; }
#undef f
int main(void) {
  int in_x = (int)(2147483647LL);
  int r = f_A(in_x);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
