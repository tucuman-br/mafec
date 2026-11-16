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
int f(unsigned char x) { int c = 0; for (int i = 0; i < 8; i++) { c ^= (x >> i) & 1; } return c; }
#undef f

#define f f_B
#line 1 "a.c"
int f(unsigned char x) { int c = 0; for (int i = 0; i < 8; i++) { c ^= (x >> i) & 1; } return c; }
#undef f

int main(void) {
  unsigned char mafec_in_x = (unsigned char)__VERIFIER_nondet_uchar();
  int mafec_ra = f_A(mafec_in_x);
  int mafec_rb = f_B(mafec_in_x);
  __ESBMC_assert(mafec_ra == mafec_rb, "MAFEC_EQUIV");
  return 0;
}
