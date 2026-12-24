#pragma once
#include "../common.metal"
#include "square.metal"
static inline float area(float side) { return offset + square(side); }
static_assert(__LINE__ == 5, "an include must not change the line numbers");
