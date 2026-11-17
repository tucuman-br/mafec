int f(unsigned char n) {
  unsigned char n__in = n;
  int s = 0; int i = 0;
  s = (int)__VERIFIER_nondet_int();
  i = (int)__VERIFIER_nondet_int();
  __ESBMC_assume((((long long)n) == ((long long)n__in) && ((long long)n) >= 0LL && ((long long)n) <= 255LL && ((long long)i) >= 0LL && ((long long)i) <= ((long long)n) && ((long long)s) >= 0LL && 2LL * ((long long)s) == ((long long)i) * ( ((long long)i) - 1LL )));
  __ESBMC_assume(!(i < n));
  return s;
}
