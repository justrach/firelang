#!/usr/bin/env python3
"""Check the ABI name of every operation in the native symbol lists."""

import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
# Independent names in numeric order, recorded from the previous dispatcher.
# Include repeated symbols when two operations share an ABI entry point.
EXPECTED = """
fire_disk_save fire_disk_read fire_disk_fault fire_disk_lock fire_disk_unlock fire_disk_write
fire_disk_load fire_disk_remove fire_tools_lines fire_tools_column fire_tools_column fire_tools_size
fire_tools_names fire_tools_jcount fire_tools_jsum fire_os_argc fire_os_arg_copy fire_os_arg_copy
fire_os_exit fire_os_open fire_os_openat fire_os_close fire_os_read fire_os_pread fire_os_write
fire_os_fstat fire_os_lstat fire_os_fstatat fire_os_isatty fire_os_opendir fire_os_fdopendir
fire_os_dirfd fire_os_readdir fire_os_closedir fire_os_getcwd fire_os_map_file fire_os_dir_readbulk
fire_os_dir_readnames fire_os_environ fire_os_cpus fire_os_now fire_os_faccessat fire_os_popen
fire_os_pclose fire_os_pipe_write fire_os_system fire_os_seek fire_os_run fire_os_chdir fire_os_errno
fire_os_ignore_sigpipe fire_os_now_us fire_os_realpath fire_os_stop fire_sys_f32_rsqrt_bits
fire_sys_f32_rsqrt_prod_bits fire_sys_f32_parse_store_bits fire_sys_f32_add fire_sys_f32_sub
fire_sys_f32_mul fire_sys_f32_div fire_sys_f32_sqrt fire_sys_f32_sin fire_sys_f32_cos fire_sys_f32_tan
fire_sys_f32_atan2 fire_sys_f32_acos fire_sys_f32_pow fire_sys_f32_exp fire_sys_f32_floor
fire_sys_f32_abs fire_sys_f32_neg fire_sys_f32_min fire_sys_f32_max fire_sys_f32_lt fire_sys_f32_le
fire_sys_f32_from_i64 fire_sys_f32_from_u64 fire_sys_f32_to_i64 fire_sys_f32_to_u64
fire_sys_f32_format_store fire_sys_f32_to_f16_bits fire_sys_cli_arg_store fire_os_clock_ns
fire_sys_console_write_store fire_sys_console_write_view fire_sys_console_exit
fire_sys_console_read_line_store fire_sys_console_flush fire_sys_store_alloc fire_sys_store_free
fire_sys_store_len fire_sys_store_u8 fire_sys_store_set_u8 fire_sys_store_u16 fire_sys_store_set_u16
fire_sys_store_u32 fire_sys_store_set_u32 fire_sys_store_u64 fire_sys_store_set_u64 fire_sys_store_word
fire_sys_store_set_word fire_sys_store_word32 fire_sys_store_set_word32 fire_sys_store_copy
fire_sys_store_cmp fire_sys_store_from_view fire_sys_store_cmp_view fire_sys_store_copy_view
fire_sys_store_lit fire_sys_store_crc32 fire_sys_store_adler32 fire_sys_store_base64
fire_sys_store_fnv1a64 fire_sys_mmap_open fire_sys_mmap_len fire_sys_mmap_copy fire_sys_mmap_u64
fire_sys_mmap_close fire_sys_read_store fire_sys_file_exists fire_sys_decode_image_store
fire_sys_file_open_write fire_sys_file_write_store fire_sys_file_close_write fire_sys_dir_mkdirs
fire_sys_metal_open fire_sys_metal_load_lib fire_sys_metal_pipeline fire_sys_metal_alloc
fire_sys_metal_mmap_buf fire_sys_metal_zero fire_sys_metal_write_u32 fire_sys_metal_write_u64
fire_sys_metal_read_u32 fire_sys_metal_upload fire_sys_metal_download fire_sys_metal_set_buf
fire_sys_metal_set_param fire_sys_metal_dispatch fire_sys_metal_barrier fire_sys_metal_sync
fire_sys_metal_stat fire_sys_metal_close fire_sys_metal_error_store fire_sys_metal_info
fire_sys_metal_device_name_store fire_sys_metal_free_buf fire_sys_metal_buf_gpu_addr
fire_sys_metal_tex_alloc_rgba8 fire_sys_metal_tex_upload_rgba8 fire_sys_metal_set_tex
fire_sys_metal_tex_free fire_sys_metal_accel_build_triangles fire_sys_metal_accel_build_instances
fire_sys_metal_set_accel fire_sys_metal_accel_free fire_sys_metal_alloc_private fire_sys_metal_copy_buf
fire_sys_metal_dispatch_indirect fire_sys_metal_set_params fire_sys_metal_alloc_fast
fire_sys_metal_exec_batch fire_sys_metal_ane_load fire_sys_metal_ane_alloc_buf fire_sys_metal_ane_submit
fire_sys_metal_ane_wait fire_sys_metal_ane_free fire_sys_metal_tex_id fire_sys_metal_accel_id
fire_sys_metal_tex_alloc fire_sys_metal_tex_upload fire_sys_f32_log fire_sys_f32_to_bf16_bits
fire_sys_metal_dyn_build fire_sys_metal_dyn_update fire_sys_store_base64_decode
fire_sys_store_decode_image fire_f64_from_i64 fire_f64_from_u64 fire_f64_to_i64 fire_f64_add
fire_f64_sub fire_f64_mul fire_f64_div fire_f64_mod fire_f64_pow fire_f64_neg fire_f64_sqrt
fire_f64_floor fire_f64_cmp fire_f64_parse fire_f64_format fire_heap_new fire_heap_len fire_heap_get
fire_heap_set fire_heap_drop fire_heap_map fire_heap_map_in_place fire_heap_failure fire_heap_status
fire_heap_success fire_heap_for fire_heap_for_range fire_heap_rows fire_heap_sum fire_heap_for_threads
fire_os_buf_free fire_heap_wait fire_heap_wake
""".split()

# All services are available on target 0. The test asks for names without
# linking the services, so it can inspect the entire table on another host.
PROBE = """
def emit(s):=let b:=say(s);pNL()
def test(i,j,f):=if i>j then 0 else let c:=emit(if f=1 then flSy(i)else if f=2 then hpSy(i)else seSy(i));test(i+1,j,f)
def main(a,b):=
let rt:=rtSetRoot(neB(67108864));
let t:=put(5,0);
let a0:=test(51,58,0)+test(70,76,0)+test(100,119,0)+test(128,129,0)+test(148,149,0)+test(152,153,0)+test(157,169,0)+test(200,323,0);
let a1:=test(1,15,1);
let a2:=test(34,38,2)+test(40,41,2)+test(60,63,2)+test(69,72,2)+test(93,93,2)+test(150,151,2);
0
"""


def main():
    if os.name != 'posix':
        print('SKIP: compiler probe needs awk and a POSIX C linker')
        return
    with tempfile.TemporaryDirectory(prefix='fire-symbols-') as folder:
        work = Path(folder)
        main = work / 'main.fire'
        main.write_text(PROBE)
        boot = ROOT / 'bootstrap'
        src = subprocess.check_output(['awk', '-f', boot / 'try/shake.awk', main,
                                       *sorted(boot.glob('*.fire'))], timeout=20)
        obj = work / 'names.o'
        obj.write_bytes(subprocess.check_output([ROOT / '.fire-build/firec', '--system'],
                                                input=src, timeout=30))
        exe = work / 'names'
        subprocess.run([os.environ.get('CC', 'cc'), obj, '-o', exe], check=True, timeout=30)
        result = subprocess.run([exe], capture_output=True, check=True, timeout=10)
        actual = result.stderr.decode().splitlines()
        if len(actual) != len(EXPECTED):
            raise AssertionError(f'expected {len(EXPECTED)} symbols, got {len(actual)}')
        for i, (got, want) in enumerate(zip(actual, EXPECTED)):
            if got != want:
                raise AssertionError(f'symbol {i} expected {want}, got {got}')
        print(f'PASS: {len(actual)} runtime symbol mappings')


if __name__ == '__main__':
    main()
