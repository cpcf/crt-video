#include <stdint.h>
#include <string.h>
void filter_rows(const uint8_t *src, uint8_t *dst, unsigned stride, unsigned width, unsigned height) {
    unsigned row = width * 4;
    if (!height) return;
    memcpy(dst,src,row);
    for (unsigned y=1; y+1<height; ++y) {
        const uint8_t *a = src+(y-1)*row, *b = a+row, *c = b+row;
        uint8_t *out = dst+y*stride;
        for (unsigned x=0; x<row; ++x) out[x] = (a[x]+2*b[x]+c[x]+2)>>2;
    }
    if (height>1) memcpy(dst+(height-1)*stride,src+(height-1)*row,row);
}
