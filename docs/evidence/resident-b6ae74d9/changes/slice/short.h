// Compare exactly n bytes. Both inputs are validated by the original caller.
// Short spans may overlap and have arbitrary alignment. For width w,
// w <= n <= 2*w covers the string with no load past either boundary.
static inline int epoch_equal(const void *left,const void *right,size_t n) {
    const unsigned char *a=left,*b=right;
    if (n>8) return !memcmp(a,b,n);
    if (n<2) return !n || *a==*b;
    if (n<4) {
        uint16_t x,y,u,v;
        memcpy(&x,a,2); memcpy(&y,b,2);
        memcpy(&u,a+(n-2),2); memcpy(&v,b+(n-2),2);
        return (x==y) & (u==v);
    }
    uint32_t x,y,u,v;
    memcpy(&x,a,4); memcpy(&y,b,4);
    memcpy(&u,a+(n-4),4); memcpy(&v,b+(n-4),4);
    return (x==y) & (u==v);
}
