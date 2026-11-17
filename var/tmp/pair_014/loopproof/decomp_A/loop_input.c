int f(unsigned char x) { int c = 0; for (int i = 0; i < 8; i++) { c ^= (x >> i) & 1; } return c; }
