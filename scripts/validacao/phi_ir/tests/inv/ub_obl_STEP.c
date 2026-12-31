extern void __ESBMC_assume(_Bool);
extern void __ESBMC_assert(_Bool, const char *);
extern int __VERIFIER_nondet_int(void);
int main(void) {
  int x = (int)__VERIFIER_nondet_int();
  __ESBMC_assume((x > 0));
  x = x + x;
  __ESBMC_assert((x > 0), "MAFEC_INV_STEP");
  return 0;
}
