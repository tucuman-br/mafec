#include <stdio.h>
#include <stdint.h>
#define f f_B
#line 1 "b.c"
int f(unsigned char n) { return n * (n + 1) / 2; }
#undef f
int main(void) {
  unsigned char in_n = (unsigned char)(1ULL);
  int r = f_B(in_n);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
