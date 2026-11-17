#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <signal.h>
#include <setjmp.h>
#define f f_A
#line 1 "a.c"
int f(int x, int y) { return (x + y) / 2; }
#undef f

#define f f_B
#line 1 "b.c"
int f(int x, int y) { return x / 2 + y / 2; }
#undef f

static sigjmp_buf mafec_jb;
static void mafec_on_trap(int s) { (void)s; siglongjmp(mafec_jb, 1); }
static int mafec_call_A(int x, int y, int *mafec_out) {
  if (sigsetjmp(mafec_jb, 0)) return 1;
  *mafec_out = f_A(x, y);
  return 0;
}
static int mafec_call_B(int x, int y, int *mafec_out) {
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
  static const long long R0[][2] = {{-2147483648LL, -2147483646LL}, {-2119646219LL, -2119646219LL}, {-1991948594LL, -1991948594LL}, {-1955424767LL, -1955424767LL}, {-1195241797LL, -1195241797LL}, {-1073741826LL, -1073741822LL}, {-1010236946LL, -1010236946LL}, {-65538LL, -65534LL}, {-32770LL, -32766LL}, {-258LL, -254LL}, {-3LL, 5LL}, {254LL, 258LL}, {32766LL, 32770LL}, {65534LL, 65538LL}, {53534568LL, 53534568LL}, {167311068LL, 167311068LL}, {747915431LL, 747915431LL}, {1048000123LL, 1048000123LL}, {1073741821LL, 1073741826LL}, {1376473807LL, 1376473807LL}, {1695474024LL, 1695474024LL}, {1899478469LL, 1899478469LL}, {2147483644LL, 2147483647LL}};
  for (int k0 = 0; k0 < 23; k0++)
  for (long long i0 = R0[k0][0]; i0 <= R0[k0][1]; i0++) {
    int x = (int)i0;
    static const long long R1[][2] = {{-2147483648LL, -2147483646LL}, {-1885426477LL, -1885426477LL}, {-1073741826LL, -1073741822LL}, {-720838576LL, -720838576LL}, {-296706596LL, -296706596LL}, {-65538LL, -65534LL}, {-32770LL, -32766LL}, {-258LL, -254LL}, {-3LL, 5LL}, {254LL, 258LL}, {32766LL, 32770LL}, {65534LL, 65538LL}, {341610619LL, 341610619LL}, {831709401LL, 831709401LL}, {961069401LL, 961069401LL}, {972122178LL, 972122178LL}, {1073741821LL, 1073741826LL}, {1124168707LL, 1124168707LL}, {1632120261LL, 1632120261LL}, {1889735034LL, 1889735034LL}, {2035437551LL, 2035437551LL}, {2081983769LL, 2081983769LL}, {2147483644LL, 2147483647LL}};
    for (int k1 = 0; k1 < 23; k1++)
    for (long long i1 = R1[k1][0]; i1 <= R1[k1][1]; i1++) {
      int y = (int)i1;
      scanned++;
      if (!((((long long)x) + ((long long)y) >= - 2147483648LL) && (((long long)x) + ((long long)y) <= 2147483647LL) && (( ((long long)x) + ((long long)y) ) / 2LL == ((long long)x) / 2LL + ((long long)y) / 2LL) && (!((x >= 0) && (x <= 100) && (y >= 0) && (y <= 100))))) continue;
      in_dom++;
      if (i0 == R0[0][0] || i0 == R0[22][1] || i1 == R1[0][0] || i1 == R1[22][1]) edge++;
      int ra = 0, rb = 0;
      int ta = mafec_call_A(x, y, &ra), tb = mafec_call_B(x, y, &rb);
      ub_a += ta; ub_b += tb; ub_both += (ta && tb);
      if (ta != tb) { u_mis++; if (w_u < 3) { w_u++; printf("W ub x=%lld y=%lld A=%s B=%s\n", (long long)x, (long long)y, ta ? "UB" : "ok", tb ? "UB" : "ok"); } }
      else if (!ta && ra != rb) { o_mis++; if (w_o < 3) { w_o++; printf("W out x=%lld y=%lld A=%lld B=%lld\n", (long long)x, (long long)y, (long long)ra, (long long)rb); } }
    }
  }
  printf("S %llu %llu %llu %llu %llu %llu %llu %llu\n", edge, scanned, in_dom, ub_a, ub_b, ub_both, u_mis, o_mis);
  return 0;
}
