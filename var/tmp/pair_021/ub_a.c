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

#define f f_A
#line 1 "a.c"
int f(int n) {
    int s = 0;
    for (int i = 0; i < n; i++) { s += 2 * i + 1; }
    return s;
}
#undef f

int main(void) {
  int mafec_in_n = (int)__VERIFIER_nondet_int();
  __ESBMC_assume(((long long)mafec_in_n) >= 0LL);
  __ESBMC_assume(((long long)mafec_in_n) <= 46340LL);
  int mafec_ra = f_A(mafec_in_n);
  (void)mafec_ra;
  return 0;
}
