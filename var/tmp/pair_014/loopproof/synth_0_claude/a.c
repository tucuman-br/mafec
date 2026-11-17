int f(unsigned char x) {
  unsigned char x__in = x;
  int c = 0; int i = 0;
  c = (int)__VERIFIER_nondet_int();
  i = (int)__VERIFIER_nondet_int();
  __ESBMC_assume((((long long)x) == ((long long)x__in) && ((long long)x) >= 0LL && ((long long)x) <= 255LL && ((long long)i) >= 0LL && ((long long)i) <= 8LL && ( ((long long)c) == 0LL || ((long long)c) == 1LL ) && ((long long)c) == ( ( ( ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) ^ ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) >> 2LL ) ) ^ ( ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) ^ ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) >> 2LL ) ) >> 1LL ) ) ) & 1LL )));
  __ESBMC_assume(!(i < 8));
  return c;
}
