#include <stdio.h>
#include <stdint.h>
#define f f_B
#line 1 "b.c"
int f(int x, int y) { return x / 2 + y / 2; }
#undef f
int main(void) {
  int in_x = (int)(-1073741823LL);
  int in_y = (int)(1073741824LL);
  int r = f_B(in_x, in_y);
  printf("MAFEC_RESULT %lld\n", (long long)r);
  return 0;
}
