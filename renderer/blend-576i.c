#include <stdint.h>
#include <stddef.h>

/* Alpha is in [0, 256]; inputs and output are packed BGRx. */
void blend(const uint8_t *a, const uint8_t *b, uint8_t *out, size_t n, unsigned alpha) {
    for (size_t i = 0; i < n; ++i)
        out[i] = (a[i] * (256 - alpha) + b[i] * alpha + 128) >> 8;
}
