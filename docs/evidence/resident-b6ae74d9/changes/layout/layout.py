"""Factor checked word accesses in the private compiler only."""
def emit_guards(ce,put):
    assert MODE in (1,2,3,4)
    how='alwaysinline' if MODE in (2,4) else 'noinline'
    for write,helper in ((False,ce),(True,put)):
        op='write' if write else 'read'
        value=', i64 %value' if write else ''
        print(f'define internal fastcc void @layout_{op}(i64 %idx{value}, ptr swiftself %arena) {how} noprofile {{')
        print('entry:')
        # Access zero is illegal for writes, before any mode read.
        if write:
            print('  %zero = icmp eq i64 %idx, 0')
            print('  br i1 %zero, label %reject, label %high\nhigh:')
        print('''  %mp = getelementptr i64, ptr %arena, i64 4
  %mode = load i64, ptr %mp, align 1
  %one = icmp eq i64 %mode, 1
  %three = icmp eq i64 %mode, 3
  %system = or i1 %one, %three
  %fits = icmp ult i64 %idx, 33554432
  %ok = and i1 %fits, %system
  br i1 %ok, label %success, label %reject
success:
  ret void
reject:''')
        print(f'  %unexpected = call fastcc i64 @f{helper}(i64 %idx{value}, ptr swiftself %arena)')
        print('  call void @llvm.trap()\n  unreachable\n}')
    print('declare void @llvm.trap()')

def access(fn,name,idx,read,args,ok):
    # Operands are already evaluated, including effectful store values.
    go,slow,end=fn.fresh(),fn.fresh(),fn.fresh()
    fn.inst(f'br i1 {ok}, label %{go}, label %{slow}, !prof !0')
    fn.label(go)
    fn.inst(f'br label %{end}')
    fn.label(slow)
    if read:
        fn.inst(f'call fastcc void @layout_read(i64 {idx}, ptr swiftself %arena)')
    else:
        x=args[1] if name==b'put' else ('1' if name==b'On' else '0')
        fn.inst(f'call fastcc void @layout_write(i64 {idx}, i64 {x}, ptr swiftself %arena)')
    fn.inst(f'br label %{end}')
    fn.label(end)
    if MODE in (3,4):
        ptr=fn.reg(f'getelementptr i64, ptr %arena, i64 {idx}')
    else:
        base=fn.reg('ptrtoint ptr %arena to i64')
        displacement=fn.reg(f'mul i64 {idx}, 8')
        addr=fn.reg(f'add i64 {base}, {displacement}')
        ptr=fn.reg(f'inttoptr i64 {addr} to ptr')
    if read:return fn.reg(f'load i64, ptr {ptr}, align 1')
    fn.inst(f'store i64 {x}, ptr {ptr}, align 1')
    return x
