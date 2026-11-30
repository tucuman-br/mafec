#include <stdint.h>
#include <string.h>
#define INIT {0x76L,0,0x6AAB061DL,-4L,0xA56D442F441AF38FLL,322,5,18446744073709551607UL,0x24L}

/* V0: struct S0 exato (bitfields + membros volatile) */
struct S0 { int8_t f0; unsigned f1 : 3; const volatile uint32_t f2; int16_t f3; uint64_t f4; volatile signed f5 : 17; signed f6 : 14; uint32_t f7; uint8_t f8; };
static const volatile struct S0 a0 = INIT, b0 = INIT;

/* V1: igual, sem nenhum volatile/const nos membros e no objeto */
struct S1 { int8_t f0; unsigned f1 : 3; uint32_t f2; int16_t f3; uint64_t f4; signed f5 : 17; signed f6 : 14; uint32_t f7; uint8_t f8; };
static struct S1 a1 = INIT, b1 = INIT;

/* V2: volatile mantido, bitfields trocados por inteiros comuns */
struct S2 { int8_t f0; unsigned f1; const volatile uint32_t f2; int16_t f3; uint64_t f4; volatile signed f5; signed f6; uint32_t f7; uint8_t f8; };
static const volatile struct S2 a2 = INIT, b2 = INIT;

/* V3: sem bitfields e sem volatile (so padding entre campos) */
struct S3 { int8_t f0; unsigned f1; uint32_t f2; int16_t f3; uint64_t f4; signed f5; signed f6; uint32_t f7; uint8_t f8; };
static struct S3 a3 = INIT, b3 = INIT;

int main(void) {
  __ESBMC_assert(memcmp((const void *)&a0, (const void *)&b0, sizeof a0) == 0, "V0_exato");
  __ESBMC_assert(memcmp((const void *)&a1, (const void *)&b1, sizeof a1) == 0, "V1_sem_volatile");
  __ESBMC_assert(memcmp((const void *)&a2, (const void *)&b2, sizeof a2) == 0, "V2_sem_bitfield");
  __ESBMC_assert(memcmp((const void *)&a3, (const void *)&b3, sizeof a3) == 0, "V3_sem_ambos");
  return 0;
}
