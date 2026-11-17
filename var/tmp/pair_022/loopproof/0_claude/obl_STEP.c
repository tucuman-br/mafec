#include <stdint.h>
extern void __ESBMC_assume(_Bool);
extern void __ESBMC_assert(_Bool, const char *);
extern char __VERIFIER_nondet_char(void);
extern unsigned char __VERIFIER_nondet_uchar(void);
extern short __VERIFIER_nondet_short(void);
extern unsigned short __VERIFIER_nondet_ushort(void);
extern int __VERIFIER_nondet_int(void);
extern unsigned int __VERIFIER_nondet_uint(void);
extern long __VERIFIER_nondet_long(void);
extern unsigned long __VERIFIER_nondet_ulong(void);

int main(void) {
  int mafec_in_n = (int)__VERIFIER_nondet_int();
  __ESBMC_assume(((long long)mafec_in_n) >= - 1LL);
  __ESBMC_assume(((long long)mafec_in_n) <= 46340LL);
  int n = mafec_in_n;
  int n__in = mafec_in_n;
  int s = 0;
  n = (int)__VERIFIER_nondet_int();
  s = (int)__VERIFIER_nondet_int();
  __ESBMC_assume((((long long)n__in) >= - 1LL && ((long long)n__in) <= 46340LL && ((long long)n) >= - 1LL && ((long long)n) <= ((long long)n__in) && ((long long)s) >= 0LL && ((long long)s) <= 1073720970LL && 2LL * ((long long)s) == ((long long)n__in) * ( ((long long)n__in) + 1LL ) - ((long long)n) * ( ((long long)n) + 1LL )));
  __ESBMC_assume((n > 0));
  { s += n; n--; }
  __ESBMC_assert(1, "MAFEC_INV_FRAME");
  __ESBMC_assert((((long long)n__in) >= - 1LL && ((long long)n__in) <= 46340LL && ((long long)n) >= - 1LL && ((long long)n) <= ((long long)n__in) && ((long long)s) >= 0LL && ((long long)s) <= 1073720970LL && 2LL * ((long long)s) == ((long long)n__in) * ( ((long long)n__in) + 1LL ) - ((long long)n) * ( ((long long)n) + 1LL )), "MAFEC_INV_STEP");
  return 0;
}
