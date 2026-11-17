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
  unsigned char mafec_in_x = (unsigned char)__VERIFIER_nondet_uchar();
  unsigned char x = mafec_in_x;
  unsigned char x__in = mafec_in_x;
  int c = 0; int i = 0;
  __ESBMC_assert((((long long)x) == ((long long)x__in) && ((long long)x) >= 0LL && ((long long)x) <= 255LL && ((long long)i) >= 0LL && ((long long)i) <= 8LL && ( ((long long)c) == 0LL || ((long long)c) == 1LL ) && ((long long)c) == ( ( ( ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) ^ ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) >> 2LL ) ) ^ ( ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) ^ ( ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) ^ ( ( ((long long)x) & ( ( 1LL << ((long long)i) ) - 1LL ) ) >> 4LL ) ) >> 2LL ) ) >> 1LL ) ) ) & 1LL )), "MAFEC_INV_INIT");
  return 0;
}
