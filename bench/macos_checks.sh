#!/bin/sh
# Shared by Apple Silicon pull-request checks and release packaging.
set -eu
set -x
python3 -B bench/check_inline.py
python3 -B bench/check_general_code.py
python3 -B bench/check_f32_argmax.py
python3 -B bench/check_frame_slots.py
python3 -B bench/check_loop_registers.py
if [ "$(uname -m)" = arm64 ]; then
    python3 -B bench/check_miscompiled.py
    python3 -B bench/check_threshold.py
    python3 -B bench/check_float_rounding.py
fi
python3 -B bench/check_loop_promises.py
python3 -B bench/check_random_loops.py
python3 -B bench/check_byte_masks.py
python3 -B bench/check_cpu_level.py
python3 -B bench/check_tool_targets.py
python3 -B bench/check_word_mem.py --arm64-only
python3 -B bench/check_indexed_mem.py
python3 -B bench/check_call_loop.py
python3 -B bench/check_system_while.py
python3 -B bench/check_system_export.py
python3 -B bench/check_system_intrinsics.py
python3 -B bench/check_system_symbols.py
python3 -B bench/check_system_map.py
python3 -B bench/check_loop_lowering.py
python3 -B bench/check_neon_word.py
python3 -B bench/check_frame_fold.py
python3 -B bench/check_map_sum.py
./firec run tests/test_sys_codecs_services.fire
./firec run tests/test_store_image.fire
python3 -B bench/check_neon_safety.py
python3 -B bench/check_checked_slices.py
python3 -B bench/check_atomics.py
python3 -B bench/check_map_pool.py
python3 -B bench/check_files.py
python3 -B bench/check_proved_runtimes.py
python3 -B bench/check_bytes_neon.py
python3 -B bench/check_pair_cores.py
python3 -B bench/check_checked_bytes_atomics.py
python3 -B bench/check_os_fire.py --require-r5 --require-r7
python3 -B bench/check_partial_heap.py
python3 -B bench/check_parallel_walk.py
python3 -B bench/check_run.py
python3 -B bench/check_cross_os_simd.py --require-simd
python3 -B bench/check_simd_mix.py
python3 -B bench/check_regloop_bugs.py --require-regloop --require-r4 --require-r5 --require-r6 --require-r7 --require-r8
python3 -B bench/check_parallel_proofs.py
python3 -B bench/check_proof_cache.py
python3 -B bench/check_live_solver.py
python3 -B bench/check_live_parallel.py
python3 -B bench/check_live_link.py
python3 -B bench/check_live_emit.py
python3 -B bench/check_live_keys.py
python3 -B bench/check_live_lexer.py
python3 -B bench/check_live_lookup.py
python3 -B bench/check_live_slice.py
python3 -B bench/check_live_share.py
python3 -B bench/check_live_terms.py
python3 -B bench/check_live_scan.py
python3 -B bench/check_live_quick.py
python3 -B bench/check_live_fastlink.py
python3 -B bench/check_live_batch.py
python3 -B bench/check_live_bind.py
python3 -B bench/check_live_overlap.py
python3 -B bench/check_live_ahead.py
python3 -B bench/check_live_queue.py
python3 -B bench/check_live_witness.py
python3 -B bench/check_live_edges.py
python3 -B bench/check_live_owner.py
python3 -B bench/check_live_sites.py
python3 -B bench/check_live_tokens.py
python3 -B bench/check_failing_inputs.py
python3 -B bench/check_run_time_checks.py
python3 -B bench/check_bit_wrap.py
python3 -B bench/check_hbench.py
python3 -B bench/check_trust_table.py
python3 -B bench/check_audit_policy.py --skip-gates --os-targets macos
