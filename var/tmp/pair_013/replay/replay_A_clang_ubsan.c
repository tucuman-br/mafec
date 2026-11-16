#include <stdio.h>
#include <stdint.h>
#define f f_A
#line 1 "a.c"
int f(unsigned char n) { int s = 0; for (int i = 0; i < n; i++) { s += i; } return s; }
#undef f
int main(void) {
  unsigned char in_n = (unsigned char)(1ULL);
  int r = f_A(in_n);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
