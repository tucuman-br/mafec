#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
static unsigned long long mafec_s = 88172645463325252ULL;
static unsigned long long mafec_rnd(void) { mafec_s ^= mafec_s << 13; mafec_s ^= mafec_s >> 7; mafec_s ^= mafec_s << 17; return mafec_s; }
static void mafec_fail(const char *w) { printf("MAFEC_DYN_FAIL %s\n", w); exit(3); }
int main(void) {
  long valid = 0; unsigned long long guard = 0;
  for (int mafec_k = 0; mafec_k < 400; mafec_k++) {
    long long mafec_raw_n = (long long)(mafec_rnd() & ((1ULL << (8 * (1 + mafec_rnd() % 4))) - 1));
    if (mafec_rnd() & 1) mafec_raw_n = -mafec_raw_n;
    if (mafec_k < 16) mafec_raw_n = (long long)(mafec_k % 4) + (mafec_k / 4) * 3;
    int n = (int)mafec_raw_n;
    if (!(((long long)n) >= - 1LL)) continue;
    if (!(((long long)n) <= 46340LL)) continue;
    int n__in = n;
    valid++;
    {
      int s = 0;
          int i = 1;
      if (!(((long long)n) == ((long long)n__in) && ((long long)n) >= - 1LL && ((long long)n) <= 46340LL && ((long long)i) >= 1LL && ((long long)i) <= 46341LL && ( ((long long)n) < 1LL ? ((long long)i) == 1LL : ((long long)i) <= ((long long)n) + 1LL ) && 2LL * ((long long)s) == ((long long)i) * ( ((long long)i) - 1LL ))) mafec_fail("INIT");
      unsigned long long it = 0;
      for (;;) {
        if (!(i <= n)) break;
        long long v0 = (((long long)n) - ((long long)i) + 1LL);
        if (v0 < 0) mafec_fail("TERM-nonneg");
        { s += i; }
        i++;
        if (!(((long long)n) == ((long long)n__in) && ((long long)n) >= - 1LL && ((long long)n) <= 46340LL && ((long long)i) >= 1LL && ((long long)i) <= 46341LL && ( ((long long)n) < 1LL ? ((long long)i) == 1LL : ((long long)i) <= ((long long)n) + 1LL ) && 2LL * ((long long)s) == ((long long)i) * ( ((long long)i) - 1LL ))) mafec_fail("STEP");
        if (!((((long long)n) - ((long long)i) + 1LL) < v0)) mafec_fail("TERM-decrease");
        if (++it > 2000000ULL) mafec_fail("CAP");
      }
    }
  }
  printf("MAFEC_DYN_OK %ld\n", valid);
  return 0;
}
