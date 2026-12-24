// Two mistakes, one here and one in an included file.
#include "lib/shapes.metal"
#include "lib/wrong.metal"

constant float here = undefined_here;
