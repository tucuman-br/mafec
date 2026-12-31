extern void __ESBMC_assume(_Bool);
extern void __ESBMC_assert(_Bool, const char *);
extern char __VERIFIER_nondet_char(void);
int main(void) {
  signed char s = 0;
  signed char i = 1;
  s = (signed char)__VERIFIER_nondet_char();
  i = (signed char)__VERIFIER_nondet_char();
  __ESBMC_assume((((int)i) >= 1 && ((int)i) <= 11 && ((int)s) == (((int)i) - 1) * ((int)i) / 2));
  __ESBMC_assume((i <= 10));
  { s += i; }
  i++;
  __ESBMC_assert((((int)i) >= 1 && ((int)i) <= 11 && ((int)s) == (((int)i) - 1) * ((int)i) / 2), "MAFEC_INV_STEP");
  return 0;
}
