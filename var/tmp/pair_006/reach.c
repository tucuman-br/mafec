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
  int mafec_in_x = (int)__VERIFIER_nondet_int();
  int mafec_in_y = (int)__VERIFIER_nondet_int();
  __ESBMC_assume(((long long)mafec_in_x) + ((long long)mafec_in_y) >= - 2147483648LL);
  __ESBMC_assume(((long long)mafec_in_x) + ((long long)mafec_in_y) <= 2147483647LL);
  __ESBMC_assume(( ((long long)mafec_in_x) + ((long long)mafec_in_y) ) / 2LL == ((long long)mafec_in_x) / 2LL + ((long long)mafec_in_y) / 2LL);
  __ESBMC_assert(0, "MAFEC_REACH");
  return 0;
}
