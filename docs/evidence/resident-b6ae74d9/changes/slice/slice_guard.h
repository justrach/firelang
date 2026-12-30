// At the sole call from gvAl to Ay, marking and gvLo are finished.
// Check their actual result. No address, spelling or flag is inherited.
// This predicate may decline on any malformed link or budget exhaustion.
// On valid Fire trees all let nodes occupy 14 contiguous low-arena cells.
static int slice_params(const uint64_t *r,uint64_t p,unsigned *fuel) {
    for (;p;p=r[p+2]) {
        if (!*fuel || p<1024 || p>r[1]-8 || r[p+7]) return 0;
        --*fuel;
    }
    return 1;
}

// A numeric pair outside a reachable expression may trip the bulk scan.
// Resolve such collisions over gR's exact child, list, loop and handler links.
static int slice_body(const uint64_t *r,uint64_t e,unsigned depth,unsigned *fuel) {
    while (e) {
        if (!depth || !*fuel || e<1024 || e>r[1]-6) return 0;
        --*fuel;
        const uint64_t k=r[e];
        if (k==126) return 1;
        if (k>=6) {
            if (k==7 && (e>r[1]-9 || r[e+8]==32)) return 0;
            if (r[e+2] && !slice_body(r,r[e+2],depth-1,fuel)) return 0;
            if (k==47) {
                for (uint64_t h=r[e+3];h;h=r[h+1]) {
                    if (!*fuel || h<1024 || h>r[1]-3) return 0;
                    --*fuel;
                    if (!slice_body(r,r[h+2],depth-1,fuel)) return 0;
                }
            } else if (r[e+3] && !slice_body(r,r[e+3],depth-1,fuel)) return 0;
            if (r[e+4] && !slice_body(r,r[e+4],depth-1,fuel)) return 0;
            if (k==24 && (e>r[1]-10 || !slice_body(r,r[e+9],depth-1,fuel))) return 0;
        }
        e=r[e+5];
    }
    return 1;
}

static unsigned slice_possible(const uint64_t *r,uint64_t z) {
    unsigned possible=0;
    for (uint64_t i=1024;i+8<z;++i)
        possible|=(r[i]==7) & (r[i+8]==32);
    return possible;
}

uint64_t fire_slice_clear(const uint64_t *r,uint64_t l,uint64_t acc) {
    if (!r || acc || r[1]<1024 || r[1]>8380000) return 0;
    const uint64_t z=r[1],t=r[100];
    if (t!=r[295] || t<1024 || t>z-509) return 0;
    unsigned fuel=262144;
    // Both ordinary and std. lookups resolve through the current 509 heads.
    for (uint64_t j=0;j<509;++j) {
        for (uint64_t d=r[t+j];d;d=r[d+12]) {
            if (!fuel || d<1024 || d>z-13) return 0;
            --fuel;
            if (!slice_params(r,r[d+2],&fuel)) return 0;
        }
    }
    const unsigned possible=slice_possible(r,z);
    for (;l;l=r[l+1]) {
        if (!fuel || l<1024 || l>z-2) return 0;
        --fuel;
        const uint64_t d=r[l];
        if (d<1024 || d>z-14) return 0;
        if (r[d]==3 || r[d+13]) continue;
        if (!slice_params(r,r[d+2],&fuel)) return 0;
        if (possible && !slice_body(r,r[d+6],128,&fuel)) return 0;
    }
    return 1;
}
