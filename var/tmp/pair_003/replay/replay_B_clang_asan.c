#include <stdio.h>
#include <stdint.h>
#define f f_B
#line 1 "b.c"
int f(int x) { return (x + 1) / 2; }
#undef f
int main(void) {
  int in_x = (int)(2147483647LL);
  int r = f_B(in_x);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
