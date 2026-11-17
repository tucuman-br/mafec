#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <signal.h>
#include <setjmp.h>
#define f f_A
#line 1 "a.c"
int f(signed char x) { return x >> 1; }
#undef f

#define f f_B
#line 1 "b.c"
int f(signed char x) { return (unsigned char)x >> 1; }
#undef f

static sigjmp_buf mafec_jb;
static void mafec_on_trap(int s) { (void)s; siglongjmp(mafec_jb, 1); }
static int mafec_call_A(signed char x, int *mafec_out) {
  if (sigsetjmp(mafec_jb, 0)) return 1;
  *mafec_out = f_A(x);
  return 0;
}
static int mafec_call_B(signed char x, int *mafec_out) {
  if (sigsetjmp(mafec_jb, 0)) return 1;
  *mafec_out = f_B(x);
  return 0;
}
int main(void) {
  struct sigaction sa; memset(&sa, 0, sizeof sa);
  sa.sa_handler = mafec_on_trap; sigemptyset(&sa.sa_mask); sa.sa_flags = SA_NODEFER;
  sigaction(SIGILL, &sa, 0); sigaction(SIGTRAP, &sa, 0); sigaction(SIGFPE, &sa, 0);
  unsigned long long edge = 0, scanned = 0, in_dom = 0, ub_a = 0, ub_b = 0, ub_both = 0, u_mis = 0, o_mis = 0;
  int w_u = 0, w_o = 0;
  static const long long R0[][2] = {{-128LL, -125LL}, {-123LL, -123LL}, {-117LL, -117LL}, {-110LL, -110LL}, {-106LL, -106LL}, {-103LL, -103LL}, {-75LL, -75LL}, {-66LL, -62LL}, {-38LL, -38LL}, {-3LL, 3LL}, {7LL, 7LL}, {24LL, 24LL}, {61LL, 65LL}, {68LL, 68LL}, {125LL, 127LL}};
  for (int k0 = 0; k0 < 15; k0++)
  for (long long i0 = R0[k0][0]; i0 <= R0[k0][1]; i0++) {
    signed char x = (signed char)i0;
    scanned++;
    if (!((((long long)x) >= 0LL) && (!(1)))) continue;
    in_dom++;
    if (i0 == R0[0][0] || i0 == R0[14][1]) edge++;
    int ra = 0, rb = 0;
    int ta = mafec_call_A(x, &ra), tb = mafec_call_B(x, &rb);
    ub_a += ta; ub_b += tb; ub_both += (ta && tb);
    if (ta != tb) { u_mis++; if (w_u < 3) { w_u++; printf("W ub x=%lld A=%s B=%s\n", (long long)x, ta ? "UB" : "ok", tb ? "UB" : "ok"); } }
    else if (!ta && ra != rb) { o_mis++; if (w_o < 3) { w_o++; printf("W out x=%lld A=%lld B=%lld\n", (long long)x, (long long)ra, (long long)rb); } }
  }
  printf("S %llu %llu %llu %llu %llu %llu %llu %llu\n", edge, scanned, in_dom, ub_a, ub_b, ub_both, u_mis, o_mis);
  return 0;
}
