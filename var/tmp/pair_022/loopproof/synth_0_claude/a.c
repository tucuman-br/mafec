int f(int n) {
  int n__in = n;
  int s = 0;
  n = (int)__VERIFIER_nondet_int();
  s = (int)__VERIFIER_nondet_int();
  __ESBMC_assume((((long long)n__in) >= - 1LL && ((long long)n__in) <= 46340LL && ((long long)n) >= - 1LL && ((long long)n) <= ((long long)n__in) && ((long long)s) >= 0LL && ((long long)s) <= 1073720970LL && 2LL * ((long long)s) == ((long long)n__in) * ( ((long long)n__in) + 1LL ) - ((long long)n) * ( ((long long)n) + 1LL )));
  __ESBMC_assume(!(n > 0));
  return s;
}
