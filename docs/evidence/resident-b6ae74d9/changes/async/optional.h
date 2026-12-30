// Dynamic role 1 is the optional equality test in zw, 2 the capacity
// check in smBB. These values are private predictions, never replies.
// Keep r[533] untouched. Other optional calls retain their old schedule.
static unsigned tagged_role(const uint64_t *r,uint64_t m) {
    return m==20000 && !r[533] && !r[357] &&
        (optional_role==PROVED || optional_role==GAVE_UP) ? optional_role : 0;
}
static unsigned role_dispatch(const uint64_t *r,uint64_t m) {
    return (OPTIONAL_MODE & 2) && pipeline_attempt==3 && r[304]==Q_WRITER &&
        !r[8] && populated && !qu.single && bound_policy.defer_remainder &&
        !bound_policy.audit && !accel.log && br_optional.mode==1 &&
        !br_optional.log && r[151]>r[160] && r[151]-r[160]<=32768 &&
        r[151]<=TEXT_LIMIT-256 && tagged_role(r,m);
}
uint64_t fire_optional_dispatch(const uint64_t *r,uint64_t m) {
    return role_dispatch(r,m) ? optional_role : 0;
}
