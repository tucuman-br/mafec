#include <stdio.h>
#include <stdint.h>
#define f f_A
#line 1 "a.c"
int f(int n) {
    int s = 0;
    for (int i = 0; i < n; i++) { s += 2 * i + 1; }
    return s;
}
#undef f
int main(void) {
  int in_n = (int)(-2147483648LL);
  int r = f_A(in_n);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
