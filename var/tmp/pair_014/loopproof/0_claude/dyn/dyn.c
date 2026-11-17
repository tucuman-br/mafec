#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
static unsigned long long mafec_s = 88172645463325252ULL;
static unsigned long long mafec_rnd(void) { mafec_s ^= mafec_s << 13; mafec_s ^= mafec_s >> 7; mafec_s ^= mafec_s << 17; return mafec_s; }
static void mafec_fail(const char *w) { printf("MAFEC_DYN_FAIL %s\n", w); exit(3); }
int main(void) {
  long valid = 0; unsigned long long guard = 0;
  for (int mafec_k = 0; mafec_k < 400; mafec_k++) {
    long long mafec_raw_x = (long long)(mafec_rnd() & ((1ULL << (8 * (1 + mafec_rnd() % 4))) - 1));
    if (mafec_rnd() & 1) mafec_raw_x = -mafec_raw_x;
    if (mafec_k < 16) mafec_raw_x = (long long)(mafec_k % 4) + (mafec_k / 4) * 3;
    unsigned char x = (unsigned char)mafec_raw_x;
    unsigned char x__in = x;
    valid++;
    {
      int c = 0; int i = 0;
      if (!(((long long)x) == ((long long)x__in) && ((long long)x) >= 0LL && ((long long)x) <= 255LL && ((long long)i) >= 0LL && ((long long)i) <= 8LL && ( ((long long)c) == 0LL || ((long long)c) == 1LL ) && ((long long)c) == ( ( ( ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) ^ ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) >> 2LL ) ) ^ ( ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) ^ ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) >> 2LL ) ) >> 1LL ) ) ) & 1LL ))) mafec_fail("INIT");
      unsigned long long it = 0;
      for (;;) {
        if (!(i < 8)) break;
        long long v0 = (8LL - ((long long)i));
        if (v0 < 0) mafec_fail("TERM-nonneg");
        { c ^= (x >> i) & 1; }
        i++;
        if (!(((long long)x) == ((long long)x__in) && ((long long)x) >= 0LL && ((long long)x) <= 255LL && ((long long)i) >= 0LL && ((long long)i) <= 8LL && ( ((long long)c) == 0LL || ((long long)c) == 1LL ) && ((long long)c) == ( ( ( ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) ^ ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) >> 2LL ) ) ^ ( ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) ^ ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) >> 2LL ) ) >> 1LL ) ) ) & 1LL ))) mafec_fail("STEP");
        if (!((8LL - ((long long)i)) < v0)) mafec_fail("TERM-decrease");
        if (++it > 2000000ULL) mafec_fail("CAP");
      }
    }
  }
  printf("MAFEC_DYN_OK %ld\n", valid);
  return 0;
}
