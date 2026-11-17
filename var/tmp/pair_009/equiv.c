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
int f(unsigned char x, unsigned char y) { int s = x + y; return s > 255 ? 255 : s; }
#undef f

#define f f_B
#line 1 "b.c"
int f(unsigned char x, unsigned char y) { int s = x + y; return s >= 255 ? 254 : s; }
#undef f

int main(void) {
  unsigned char mafec_in_x = (unsigned char)__VERIFIER_nondet_uchar();
  unsigned char mafec_in_y = (unsigned char)__VERIFIER_nondet_uchar();
  __ESBMC_assume(((long long)mafec_in_x) + ((long long)mafec_in_y) < 255LL);
  int mafec_ra = f_A(mafec_in_x, mafec_in_y);
  int mafec_rb = f_B(mafec_in_x, mafec_in_y);
  __ESBMC_assert(mafec_ra == mafec_rb, "MAFEC_EQUIV");
  return 0;
}
