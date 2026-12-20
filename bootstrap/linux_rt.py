#!/usr/bin/env python3
"""Emit a Linux x86-64 ET_REL syscall runtime: _start plus libc-shaped stubs.

Assembled with GNU as at link time and linked with
`ld -nostdlib -static -e _start` so Fire programs map no glibc and no
dynamic linker. Allocation is a bump pointer over anonymous mmap with LIFO
free. No tracked .s/.c — the assembler source lives in this file.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile

GAS = r"""
.intel_syntax noprefix
.text
.p2align 4

.global _start
_start:
    xor ebp, ebp
    mov rdi, [rsp]
    lea rsi, [rsp + 8]
    and rsp, -16
    call main
    mov edi, eax
    mov eax, 231
    syscall
1:
    jmp 1b

.global write
write:
    mov eax, 1
    syscall
    ret

.global read
read:
    xor eax, eax
    syscall
    ret

.global exit
.global _exit
exit:
_exit:
    mov eax, 231
    syscall
    jmp 1b

.global abort
abort:
    mov edi, 127
    jmp exit

.global mmap
mmap:
    mov r10, rcx
    mov eax, 9
    syscall
    ret

.global brk
brk:
    mov eax, 12
    syscall
    ret

.global open
open:
    mov eax, 2
    syscall
    ret

.global close
close:
    mov eax, 3
    syscall
    ret

.global lseek
lseek:
    mov eax, 8
    syscall
    ret

.global memcpy
memcpy:
    mov rax, rdi
    mov rcx, rdx
    cld
    rep movsb
    ret

.global memmove
memmove:
    mov rax, rdi
    cmp rdi, rsi
    je .mv_done
    ja .mv_back
.mv_fwd:
    mov rcx, rdx
    cld
    rep movsb
    ret
.mv_back:
    mov rcx, rsi
    add rcx, rdx
    cmp rdi, rcx
    jae .mv_fwd
    lea rdi, [rdi + rdx - 1]
    lea rsi, [rsi + rdx - 1]
    mov rcx, rdx
    std
    rep movsb
    cld
.mv_done:
    ret

.global memset
memset:
    mov r8, rdi
    mov eax, esi
    mov rcx, rdx
    cld
    rep stosb
    mov rax, r8
    ret

.global memcmp
memcmp:
    xor eax, eax
    test rdx, rdx
    jz .mc_done
    mov rcx, rdx
    repe cmpsb
    je .mc_done
    movzx eax, byte ptr [rdi - 1]
    movzx ecx, byte ptr [rsi - 1]
    sub eax, ecx
.mc_done:
    ret

.global memchr
memchr:
    mov rcx, rdx
    mov eax, esi
    test rcx, rcx
    jz .mchr_none
    cld
    repne scasb
    jne .mchr_none
    lea rax, [rdi - 1]
    ret
.mchr_none:
    xor eax, eax
    ret

.global strlen
strlen:
    mov rax, rdi
.sl_loop:
    cmp byte ptr [rax], 0
    je .sl_done
    inc rax
    jmp .sl_loop
.sl_done:
    sub rax, rdi
    ret

.global strcmp
strcmp:
.sc_loop:
    movzx eax, byte ptr [rdi]
    movzx ecx, byte ptr [rsi]
    cmp eax, ecx
    jne .sc_diff
    test eax, eax
    je .sc_diff
    inc rdi
    inc rsi
    jmp .sc_loop
.sc_diff:
    sub eax, ecx
    ret

.global strncmp
strncmp:
    xor eax, eax
    test rdx, rdx
    jz .sn_done
.sn_loop:
    movzx eax, byte ptr [rdi]
    movzx ecx, byte ptr [rsi]
    cmp eax, ecx
    jne .sn_diff
    test eax, eax
    je .sn_done
    inc rdi
    inc rsi
    dec rdx
    jnz .sn_loop
    xor eax, eax
    ret
.sn_diff:
    sub eax, ecx
.sn_done:
    ret

.global strcpy
strcpy:
    mov rax, rdi
.sx_loop:
    movzx ecx, byte ptr [rsi]
    mov [rdi], cl
    inc rsi
    inc rdi
    test cl, cl
    jnz .sx_loop
    ret

.global strncpy
strncpy:
    mov rax, rdi
    test rdx, rdx
    jz .sy_done
.sy_copy:
    movzx ecx, byte ptr [rsi]
    mov [rdi], cl
    inc rsi
    inc rdi
    dec rdx
    jz .sy_done
    test cl, cl
    jnz .sy_copy
.sy_pad:
    test rdx, rdx
    jz .sy_done
    mov byte ptr [rdi], 0
    inc rdi
    dec rdx
    jmp .sy_pad
.sy_done:
    ret

.global strcat
strcat:
    mov rax, rdi
.sa_find:
    cmp byte ptr [rdi], 0
    je .sa_copy
    inc rdi
    jmp .sa_find
.sa_copy:
    movzx ecx, byte ptr [rsi]
    mov [rdi], cl
    inc rsi
    inc rdi
    test cl, cl
    jnz .sa_copy
    ret

.global strchr
strchr:
    mov eax, esi
.sch_loop:
    movzx ecx, byte ptr [rdi]
    cmp ecx, eax
    je .sch_hit
    test ecx, ecx
    je .sch_miss
    inc rdi
    jmp .sch_loop
.sch_hit:
    mov rax, rdi
    ret
.sch_miss:
    xor eax, eax
    ret

.global strrchr
strrchr:
    xor r8, r8
    mov eax, esi
.sr_loop:
    movzx ecx, byte ptr [rdi]
    cmp ecx, eax
    jne .sr_next
    mov r8, rdi
.sr_next:
    test ecx, ecx
    je .sr_done
    inc rdi
    jmp .sr_loop
.sr_done:
    mov rax, r8
    ret

.global atoi
.global atol
atoi:
atol:
    xor eax, eax
    xor r8d, r8d
.at_sp:
    movzx ecx, byte ptr [rdi]
    cmp cl, 32
    je .at_skip
    cmp cl, 9
    jb .at_sign
    cmp cl, 13
    jbe .at_skip
    jmp .at_sign
.at_skip:
    inc rdi
    jmp .at_sp
.at_sign:
    cmp cl, 45
    jne .at_plus
    mov r8d, 1
    inc rdi
    jmp .at_digits
.at_plus:
    cmp cl, 43
    jne .at_digits
    inc rdi
.at_digits:
    movzx ecx, byte ptr [rdi]
    cmp cl, 48
    jb .at_end
    cmp cl, 57
    ja .at_end
    imul rax, rax, 10
    lea rax, [rax + rcx - 48]
    inc rdi
    jmp .at_digits
.at_end:
    test r8d, r8d
    jz .at_ret
    neg rax
.at_ret:
    ret

# 16-byte header: [size][prev_last]. Payload is 16-byte aligned.
# LIFO free pops the bump pointer; other frees leak until exit.
.global malloc
malloc:
    push rbx
    push r12
    mov rbx, rdi
    add rbx, 31
    jc .ma_fail
    and rbx, -16
    test rbx, rbx
    jnz .ma_need
    mov rbx, 16
.ma_need:
    mov r12, [rip + heap_next]
    test r12, r12
    jnz .ma_have
    mov edi, 0x200000
    call map_chunk
    test rax, rax
    jz .ma_fail
    mov r12, rax
.ma_have:
    mov rcx, r12
    add rcx, rbx
    jc .ma_grow
    cmp rcx, [rip + heap_end]
    jbe .ma_take
.ma_grow:
    mov rdi, rbx
    cmp rdi, 0x200000
    jae .ma_big
    mov edi, 0x200000
.ma_big:
    call map_chunk
    test rax, rax
    jz .ma_fail
    mov r12, rax
    lea rcx, [r12 + rbx]
.ma_take:
    mov rax, [rip + heap_last]
    mov [r12], rbx
    mov [r12 + 8], rax
    mov [rip + heap_last], r12
    mov [rip + heap_next], rcx
    lea rax, [r12 + 16]
    pop r12
    pop rbx
    ret
.ma_fail:
    xor eax, eax
    pop r12
    pop rbx
    ret

# rdi = at least this many bytes, page-rounded. Returns base or 0.
map_chunk:
    add rdi, 4095
    jc .map_fail
    and rdi, -4096
    mov rsi, rdi
    xor edi, edi
    mov edx, 3
    mov r10d, 0x22
    mov r8, -1
    xor r9d, r9d
    mov eax, 9
    syscall
    cmp rax, -4096
    ja .map_fail
    mov [rip + heap_next], rax
    add rsi, rax
    mov [rip + heap_end], rsi
    mov qword ptr [rip + heap_last], 0
    ret
.map_fail:
    xor eax, eax
    ret

.global free
free:
    test rdi, rdi
    jz .fr_done
    sub rdi, 16
    cmp rdi, [rip + heap_last]
    jne .fr_done
    mov rax, [rdi + 8]
    mov [rip + heap_next], rdi
    mov [rip + heap_last], rax
.fr_done:
    ret

.global calloc
calloc:
    push rbx
    mov rax, rdi
    mul rsi
    test rdx, rdx
    jnz .ca_fail
    mov rbx, rax
    mov rdi, rax
    call malloc
    test rax, rax
    jz .ca_fail
    mov rdi, rax
    xor esi, esi
    mov rdx, rbx
    mov rbx, rax
    call memset
    mov rax, rbx
    pop rbx
    ret
.ca_fail:
    xor eax, eax
    pop rbx
    ret

.global realloc
realloc:
    push rbx
    push r12
    push r13
    mov rbx, rdi
    mov r12, rsi
    test rdi, rdi
    jnz .re_have
    mov rdi, rsi
    call malloc
    jmp .re_out
.re_have:
    test rsi, rsi
    jnz .re_size
    call free
    xor eax, eax
    jmp .re_out
.re_size:
    lea r13, [rbx - 16]
    mov rdi, r12
    add rdi, 31
    jc .re_copy
    and rdi, -16
    cmp rdi, 16
    jae .re_need
    mov edi, 16
.re_need:
    cmp r13, [rip + heap_last]
    jne .re_copy
    mov rcx, r13
    add rcx, rdi
    jc .re_copy
    cmp rcx, [rip + heap_end]
    ja .re_copy
    mov [r13], rdi
    mov [rip + heap_next], rcx
    mov rax, rbx
    jmp .re_out
.re_copy:
    mov rdi, r12
    call malloc
    test rax, rax
    jz .re_out
    mov r12, rax
    mov rdx, [r13]
    sub rdx, 16
    mov rdi, rax
    mov rsi, rbx
    call memcpy
    mov rdi, rbx
    call free
    mov rax, r12
.re_out:
    pop r13
    pop r12
    pop rbx
    ret

.global putchar
putchar:
    push rdi
    mov rsi, rsp
    mov edi, 1
    mov edx, 1
    mov eax, 1
    syscall
    pop rcx
    cmp rax, 1
    jne .pc_err
    mov eax, ecx
    movzx eax, al
    ret
.pc_err:
    mov rax, -1
    ret

# printf(fmt, ...): %% %c %s %d %i %u %ld %lu %lld %llu %x %X %p
# Writes stdout. No floating point.
.global printf
printf:
    push rbp
    mov rbp, rsp
    push rbx
    push r12
    push r13
    push r14
    push r15
    sub rsp, 4136
    mov r12, rdi
    lea r15, [rbp - 80]
    mov [r15], rsi
    mov [r15 + 8], rdx
    mov [r15 + 16], rcx
    mov [r15 + 24], r8
    mov [r15 + 32], r9
    xor r14d, r14d
    lea r13, [rbp - 80 - 4096]
    xor ebx, ebx
.pf_loop:
    movzx eax, byte ptr [r12]
    test al, al
    jz .pf_flush
    inc r12
    cmp al, 37
    je .pf_spec
    call pf_putc
    jmp .pf_loop
.pf_spec:
    movzx eax, byte ptr [r12]
    test al, al
    jz .pf_flush
    inc r12
    cmp al, 37
    je .pf_pct
    cmp al, 108
    je .pf_l
    cmp al, 122
    je .pf_l
    jmp .pf_conv
.pf_l:
    movzx eax, byte ptr [r12]
    test al, al
    jz .pf_flush
    inc r12
    cmp al, 108
    jne .pf_conv
    movzx eax, byte ptr [r12]
    test al, al
    jz .pf_flush
    inc r12
.pf_conv:
    cmp al, 115
    je .pf_s
    cmp al, 99
    je .pf_c
    cmp al, 100
    je .pf_d
    cmp al, 105
    je .pf_d
    cmp al, 117
    je .pf_u
    cmp al, 120
    je .pf_x
    cmp al, 88
    je .pf_X
    cmp al, 112
    je .pf_p
    call pf_putc
    jmp .pf_loop
.pf_pct:
    call pf_putc
    jmp .pf_loop
.pf_c:
    call pf_arg
    call pf_putc
    jmp .pf_loop
.pf_s:
    call pf_arg
    mov rdi, rax
    test rdi, rdi
    jnz .pf_s_ok
    lea rdi, [rip + nullstr]
.pf_s_ok:
    call pf_puts
    jmp .pf_loop
.pf_d:
    call pf_arg
    mov rdi, rax
    mov esi, 10
    mov edx, 1
    call pf_num
    jmp .pf_loop
.pf_u:
    call pf_arg
    mov rdi, rax
    mov esi, 10
    xor edx, edx
    call pf_num
    jmp .pf_loop
.pf_x:
    call pf_arg
    mov rdi, rax
    mov esi, 16
    xor edx, edx
    call pf_num
    jmp .pf_loop
.pf_X:
    call pf_arg
    mov rdi, rax
    mov esi, 16
    mov edx, 2
    call pf_num
    jmp .pf_loop
.pf_p:
    mov al, 48
    call pf_putc
    mov al, 120
    call pf_putc
    call pf_arg
    mov rdi, rax
    mov esi, 16
    xor edx, edx
    call pf_num
    jmp .pf_loop
.pf_flush:
    test ebx, ebx
    jz .pf_ret
    mov edi, 1
    mov rsi, r13
    mov edx, ebx
    mov eax, 1
    syscall
    xor ebx, ebx
.pf_ret:
    mov eax, 1
    add rsp, 4136
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbx
    pop rbp
    ret

pf_arg:
    cmp r14d, 5
    jae .pf_stack
    mov eax, r14d
    inc r14d
    mov rax, [r15 + rax * 8]
    ret
.pf_stack:
    mov eax, r14d
    sub eax, 5
    inc r14d
    mov rax, [rbp + 16 + rax * 8]
    ret

pf_putc:
    cmp ebx, 4096
    jb .pc_put
    push rax
    mov edi, 1
    mov rsi, r13
    mov edx, ebx
    mov eax, 1
    syscall
    xor ebx, ebx
    pop rax
.pc_put:
    mov [r13 + rbx], al
    inc ebx
    ret

pf_puts:
.ps_loop:
    movzx eax, byte ptr [rdi]
    test al, al
    jz .ps_done
    push rdi
    call pf_putc
    pop rdi
    inc rdi
    jmp .ps_loop
.ps_done:
    ret

# rdi=value esi=base edx: bit0 signed, bit1 uppercase hex
# Keep r13 as printf's buffer; syscall clobbers rcx/r11 only.
pf_num:
    push r12
    mov r12, rdi
    mov r8d, esi
    mov r9d, edx
    test r9d, 1
    jz .pn_abs
    test r12, r12
    jns .pn_abs
    mov al, 45
    call pf_putc
    neg r12
.pn_abs:
    sub rsp, 32
    xor ecx, ecx
    mov rax, r12
    test rax, rax
    jnz .pn_div
    mov byte ptr [rsp], 48
    mov ecx, 1
    jmp .pn_out
.pn_div:
    xor edx, edx
    div r8
    cmp dl, 10
    jb .pn_digit
    add dl, 87
    test r9d, 2
    jz .pn_store
    sub dl, 32
    jmp .pn_store
.pn_digit:
    add dl, 48
.pn_store:
    mov [rsp + rcx], dl
    inc ecx
    test rax, rax
    jnz .pn_div
.pn_out:
    dec ecx
    js .pn_fin
    movzx eax, byte ptr [rsp + rcx]
    push rcx
    push r8
    push r9
    call pf_putc
    pop r9
    pop r8
    pop rcx
    jmp .pn_out
.pn_fin:
    add rsp, 32
    pop r12
    ret

.section .rodata
nullstr:
    .asciz "(null)"

.bss
.align 8
heap_next:
    .quad 0
heap_last:
    .quad 0
heap_end:
    .quad 0

.section .note.GNU-stack,"",@progbits
"""


def assemble(path: str) -> None:
    fd, src = tempfile.mkstemp(prefix='fire-linux-rt.', suffix='.s')
    try:
        with os.fdopen(fd, 'w', encoding='ascii') as handle:
            handle.write(GAS)
        subprocess.run(['as', '--64', '-o', path, src], check=True)
    finally:
        os.unlink(src)


def main() -> int:
    if len(sys.argv) != 2:
        sys.stderr.write('usage: linux_rt.py OUT.o\n')
        return 2
    assemble(sys.argv[1])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
