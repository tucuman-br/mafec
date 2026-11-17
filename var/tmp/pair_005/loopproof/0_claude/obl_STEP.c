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
      int i = 1;
  s = (int)__VERIFIER_nondet_int();
  i = (int)__VERIFIER_nondet_int();
  __ESBMC_assume((((long long)n) == ((long long)n__in) && ((long long)n) >= - 1LL && ((long long)n) <= 46340LL && ((long long)i) >= 1LL && ((long long)i) <= 46341LL && ( ((long long)n) < 1LL ? ((long long)i) == 1LL : ((long long)i) <= ((long long)n) + 1LL ) && 2LL * ((long long)s) == ((long long)i) * ( ((long long)i) - 1LL )));
  __ESBMC_assume((i <= n));
  int n__s = n;
  { s += i; }
  i++;
  __ESBMC_assert(n == n__s, "MAFEC_INV_FRAME");
  __ESBMC_assert((((long long)n) == ((long long)n__in) && ((long long)n) >= - 1LL && ((long long)n) <= 46340LL && ((long long)i) >= 1LL && ((long long)i) <= 46341LL && ( ((long long)n) < 1LL ? ((long long)i) == 1LL : ((long long)i) <= ((long long)n) + 1LL ) && 2LL * ((long long)s) == ((long long)i) * ( ((long long)i) - 1LL )), "MAFEC_INV_STEP");
  return 0;
}
