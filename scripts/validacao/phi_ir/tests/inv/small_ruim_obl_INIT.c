extern void __ESBMC_assume(_Bool);
extern void __ESBMC_assert(_Bool, const char *);
extern char __VERIFIER_nondet_char(void);
int main(void) {
  signed char s = 0;
  signed char i = 1;
  __ESBMC_assert((((int)i) >= 1 && ((int)i) <= 11 && ((int)s) == (((int)i) + 1) * ((int)i) / 2), "MAFEC_INV_INIT");
  return 0;
}
