int f(int n) {
  int n__in = n;
  int s = 0;
      int i = 1;
  s = (int)__VERIFIER_nondet_int();
  i = (int)__VERIFIER_nondet_int();
  __ESBMC_assume((((long long)n) == ((long long)n__in) && ((long long)n) >= - 1LL && ((long long)n) <= 46340LL && ((long long)i) >= 1LL && ((long long)i) <= 46341LL && ( ((long long)n) < 1LL ? ((long long)i) == 1LL : ((long long)i) <= ((long long)n) + 1LL ) && 2LL * ((long long)s) == ((long long)i) * ( ((long long)i) - 1LL )));
  __ESBMC_assume(!(i <= n));
  return s;
}
