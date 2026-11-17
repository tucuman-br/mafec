#include <stdio.h>
#include <stdint.h>
#define f f_B
#line 1 "b.c"
int f(int n) { return n * (n + 1) / 2; }
#undef f
int main(void) {
  int in_n = (int)(-2147483648LL);
  int r = f_B(in_n);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
