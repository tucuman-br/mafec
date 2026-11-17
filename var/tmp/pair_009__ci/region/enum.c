#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <signal.h>
#include <setjmp.h>
#define f f_A
#line 1 "a.c"
int f(unsigned char x, unsigned char y) { int s = x + y; return s > 255 ? 255 : s; }
#undef f

#define f f_B
#line 1 "b.c"
int f(unsigned char x, unsigned char y) { int s = x + y; return s >= 255 ? 254 : s; }
#undef f

static sigjmp_buf mafec_jb;
static void mafec_on_trap(int s) { (void)s; siglongjmp(mafec_jb, 1); }
static int mafec_call_A(unsigned char x, unsigned char y, int *mafec_out) {
  if (sigsetjmp(mafec_jb, 0)) return 1;
  *mafec_out = f_A(x, y);
  return 0;
}
static int mafec_call_B(unsigned char x, unsigned char y, int *mafec_out) {
  if (sigsetjmp(mafec_jb, 0)) return 1;
  *mafec_out = f_B(x, y);
  return 0;
}
int main(void) {
  struct sigaction sa; memset(&sa, 0, sizeof sa);
  sa.sa_handler = mafec_on_trap; sigemptyset(&sa.sa_mask); sa.sa_flags = SA_NODEFER;
  sigaction(SIGILL, &sa, 0); sigaction(SIGTRAP, &sa, 0); sigaction(SIGFPE, &sa, 0);
  unsigned long long edge = 0, scanned = 0, in_dom = 0, ub_a = 0, ub_b = 0, ub_both = 0, u_mis = 0, o_mis = 0;
  int w_u = 0, w_o = 0;
  static const long long R0[][2] = {{0LL, 3LL}, {5LL, 5LL}, {11LL, 11LL}, {18LL, 18LL}, {22LL, 22LL}, {25LL, 25LL}, {53LL, 53LL}, {62LL, 62LL}, {90LL, 90LL}, {125LL, 129LL}, {135LL, 135LL}, {152LL, 152LL}, {196LL, 196LL}, {252LL, 255LL}};
  for (int k0 = 0; k0 < 14; k0++)
  for (long long i0 = R0[k0][0]; i0 <= R0[k0][1]; i0++) {
    unsigned char x = (unsigned char)i0;
    static const long long R1[][2] = {{0LL, 3LL}, {7LL, 7LL}, {31LL, 31LL}, {70LL, 70LL}, {79LL, 79LL}, {113LL, 113LL}, {125LL, 129LL}, {135LL, 135LL}, {137LL, 137LL}, {142LL, 142LL}, {169LL, 169LL}, {171LL, 171LL}, {180LL, 180LL}, {189LL, 189LL}, {252LL, 255LL}};
    for (int k1 = 0; k1 < 15; k1++)
    for (long long i1 = R1[k1][0]; i1 <= R1[k1][1]; i1++) {
      unsigned char y = (unsigned char)i1;
      scanned++;
      if (!((((long long)x) + ((long long)y) < 255LL) && (!(1)))) continue;
      in_dom++;
      if (i0 == R0[0][0] || i0 == R0[13][1] || i1 == R1[0][0] || i1 == R1[14][1]) edge++;
      int ra = 0, rb = 0;
      int ta = mafec_call_A(x, y, &ra), tb = mafec_call_B(x, y, &rb);
      ub_a += ta; ub_b += tb; ub_both += (ta && tb);
      if (ta != tb) { u_mis++; if (w_u < 3) { w_u++; printf("W ub x=%llu y=%llu A=%s B=%s\n", (unsigned long long)x, (unsigned long long)y, ta ? "UB" : "ok", tb ? "UB" : "ok"); } }
      else if (!ta && ra != rb) { o_mis++; if (w_o < 3) { w_o++; printf("W out x=%llu y=%llu A=%lld B=%lld\n", (unsigned long long)x, (unsigned long long)y, (long long)ra, (long long)rb); } }
    }
  }
  printf("S %llu %llu %llu %llu %llu %llu %llu %llu\n", edge, scanned, in_dom, ub_a, ub_b, ub_both, u_mis, o_mis);
  return 0;
}
