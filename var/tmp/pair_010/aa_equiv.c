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
int f(signed char x, signed char y) { return y == 0 ? 0 : x / y; }
#undef f

#define f f_B
#line 1 "a.c"
int f(signed char x, signed char y) { return y == 0 ? 0 : x / y; }
#undef f

int main(void) {
  signed char mafec_in_x = (signed char)__VERIFIER_nondet_char();
  signed char mafec_in_y = (signed char)__VERIFIER_nondet_char();
  __ESBMC_assume(((long long)mafec_in_y) != 0LL);
  int mafec_ra = f_A(mafec_in_x, mafec_in_y);
  int mafec_rb = f_B(mafec_in_x, mafec_in_y);
  __ESBMC_assert(mafec_ra == mafec_rb, "MAFEC_EQUIV");
  return 0;
}
