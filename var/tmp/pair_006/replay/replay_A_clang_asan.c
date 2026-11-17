#include <stdio.h>
#include <stdint.h>
#define f f_A
#line 1 "a.c"
int f(int x, int y) { return (x + y) / 2; }
#undef f
int main(void) {
  int in_x = (int)(-2147483648LL);
  int in_y = (int)(-2147483648LL);
  int r = f_A(in_x, in_y);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
