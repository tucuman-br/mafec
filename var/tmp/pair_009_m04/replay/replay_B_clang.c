#include <stdio.h>
#include <stdint.h>
#define f f_B
#line 1 "b.c"
int f(unsigned char x, unsigned char y) { int s = x + y; return s >= 254 ? 254 : s; }
#undef f
int main(void) {
  unsigned char in_x = (unsigned char)(160ULL);
  unsigned char in_y = (unsigned char)(96ULL);
  int r = f_B(in_x, in_y);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
