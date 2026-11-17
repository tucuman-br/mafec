int f(unsigned char x) { x ^= x >> 4; x ^= x >> 2; x ^= x >> 1; return x & 1; }
