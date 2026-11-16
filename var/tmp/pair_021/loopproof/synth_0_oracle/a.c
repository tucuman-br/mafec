int f(int n) {
  int n__in = n;
  int s = 0;
      int i = 0;
  s = (int)__VERIFIER_nondet_int();
  i = (int)__VERIFIER_nondet_int();
  __ESBMC_assume((((long long)i) >= 0LL && ((long long)i) <= ((long long)n) && ((long long)s) == ((long long)i) * ((long long)i)));
  __ESBMC_assume(!(i < n));
  return s;
}
