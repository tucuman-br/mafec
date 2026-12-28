
/* --- prelude KLEE (acrescentado ao fim do .i) --- */
extern void klee_make_symbolic(void *, unsigned long, const char *);
extern void klee_assume(unsigned long);
extern int klee_is_symbolic(unsigned long);
extern void klee_report_error(const char *, int, const char *, const char *);
extern void exit(int);
long __VERIFIER_nondet_long(void) { long x; klee_make_symbolic(&x, sizeof x, "nl"); return x; }
unsigned long __VERIFIER_nondet_ulong(void) { unsigned long x; klee_make_symbolic(&x, sizeof x, "nu"); return x; }
/* assume concreto 0 = terminador do harness (apos o assert): caminho completo */
void __VERIFIER_assume(int c) {
  if (!klee_is_symbolic((unsigned long)c) && c == 0) exit(0);
  klee_assume(c != 0);
}
void __VERIFIER_error(void) { klee_report_error("phi", 0, "phi violada", "assert"); }
