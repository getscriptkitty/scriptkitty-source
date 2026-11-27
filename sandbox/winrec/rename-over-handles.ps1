# rename-over-handles.ps1 (sk-renameover, 2026-11-24): which open handle on a rename-over TARGET makes MoveFileEx(new, target, REPLACE_EXISTING) fail,
# and does a Read-Handle oplock on that handle (closed on break) let it through. No ScriptKitty needed.
param([string]$Dir = 'C:\ProgramData\sk-test\ht', [int]$N = 10, [string[]]$Modes = @('none', 'a7', 'r7', 'd7', 'd3', 'olR', 'olD', 'lk', 'lk0'))
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System; using System.Runtime.InteropServices; using System.Threading; using System.Diagnostics;
public static class HT {
  [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)] public static extern IntPtr CreateFileW(string n, uint acc, uint share, IntPtr sa, uint disp, uint flags, IntPtr t);
  [DllImport("kernel32.dll", SetLastError=true)] public static extern bool CloseHandle(IntPtr h);
  [DllImport("kernel32.dll", SetLastError=true)] public static extern bool CancelIoEx(IntPtr h, IntPtr ov);
  [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)] public static extern bool MoveFileExW(string a, string b, uint f);
  [DllImport("kernel32.dll", SetLastError=true)] public static extern IntPtr CreateEventW(IntPtr sa, bool manual, bool init, IntPtr name);
  [DllImport("kernel32.dll", SetLastError=true)] public static extern uint WaitForSingleObject(IntPtr h, uint ms);
  [DllImport("kernel32.dll", SetLastError=true)] public static extern bool DeviceIoControl(IntPtr h, uint code, IntPtr inb, int inl, IntPtr outb, int outl, IntPtr ret, IntPtr ov);
  static IntPtr BAD = new IntPtr(-1);
  // mode: none | a7 (READ_ATTR|WRITE_ATTR|SYNC share 7) | r7 (READ_ATTR share 7) | d7 (READ_DATA share 7) | d3 (READ_DATA share 3) | olR (READ_ATTR + RH oplock) | olD (READ_DATA + RH oplock)
  [DllImport("kernel32.dll", SetLastError=true, CharSet=CharSet.Unicode)] public static extern bool CreateHardLinkW(string n, string e, IntPtr sa);
  public static string One(string src, string tgt, string mode) {
    string opn = tgt;
    if (mode == "lk") { string l = tgt + ".lnk"; if (!CreateHardLinkW(l, tgt, IntPtr.Zero)) return "link-failed " + Marshal.GetLastWin32Error(); opn = l; }
    if (mode == "lk0") { string l = tgt + ".lnk"; if (!CreateHardLinkW(l, tgt, IntPtr.Zero)) return "link-failed " + Marshal.GetLastWin32Error(); }
    IntPtr h = BAD; IntPtr ev = IntPtr.Zero, ov = IntPtr.Zero, inb = IntPtr.Zero, outb = IntPtr.Zero; string ol = "";
    Thread waiter = null; long closedAt = -1; Stopwatch sw = Stopwatch.StartNew();
    uint acc = 0, share = 7, flags = 0x02000000;
    if (mode == "a7") acc = 0x100180;
    else if (mode == "r7" || mode == "olR" || mode == "lk") acc = 0x80;
    else if (mode == "d7" || mode == "olD") acc = 0x100081;
    else if (mode == "d3") { acc = 0x100081; share = 3; }
    if (mode.StartsWith("ol")) flags |= 0x40000000;
    if (mode != "none" && mode != "lk0") {
      h = CreateFileW(opn, acc, share, IntPtr.Zero, 3, flags, IntPtr.Zero);
      if (h == BAD) return "open-failed " + Marshal.GetLastWin32Error();
    }
    if (mode.StartsWith("ol")) {
      ev = CreateEventW(IntPtr.Zero, true, false, IntPtr.Zero);
      ov = Marshal.AllocHGlobal(32); for (int i = 0; i < 32; i++) Marshal.WriteByte(ov, i, 0); Marshal.WriteIntPtr(ov, 24, ev);
      inb = Marshal.AllocHGlobal(12); Marshal.WriteInt16(inb, 0, 1); Marshal.WriteInt16(inb, 2, 12); Marshal.WriteInt32(inb, 4, 3); Marshal.WriteInt32(inb, 8, 1);
      outb = Marshal.AllocHGlobal(24); for (int i = 0; i < 24; i++) Marshal.WriteByte(outb, i, 0); Marshal.WriteInt16(outb, 0, 1); Marshal.WriteInt16(outb, 2, 24);
      bool ok = DeviceIoControl(h, 0x00090240, inb, 12, outb, 24, IntPtr.Zero, ov);
      int e = Marshal.GetLastWin32Error();
      ol = ok ? "oplock-done-at-once " : (e == 997 ? "granted " : "oplock-err-" + e + " ");
      if (!ok && e == 997) {
        IntPtr hh = h, ee = ev;
        waiter = new Thread(() => { if (WaitForSingleObject(ee, 30000) == 0) { CloseHandle(hh); closedAt = sw.ElapsedTicks; } });
        waiter.Start();
      }
    }
    long t0 = sw.ElapsedTicks;
    bool mv = MoveFileExW(src, tgt, 1);
    int err = mv ? 0 : Marshal.GetLastWin32Error();
    long t1 = sw.ElapsedTicks;
    string brk = "";
    if (waiter != null) {
      if (!waiter.Join(200)) { CancelIoEx(h, ov); waiter.Join(2000); CloseHandle(h); brk = "no-break "; }
      else brk = "broke+closed ";
      h = BAD;
    }
    if (h != BAD) CloseHandle(h);
    double ms = (t1 - t0) * 1000.0 / Stopwatch.Frequency;
    return ol + brk + (mv ? "OK" : "ERR" + err) + " " + ms.ToString("0.000") + "ms";
  }
}
'@
New-Item -ItemType Directory -Force $Dir | Out-Null
foreach ($mode in $Modes) {
  $res = @{}
  for ($i = 0; $i -lt $N; $i++) {
    $t = Join-Path $Dir "t_${mode}_$i.txt"; $s = "$t.new"
    [IO.File]::WriteAllText($t, "orig $mode $i"); [IO.File]::WriteAllText($s, "repl $mode $i")
    $r = [HT]::One($s, $t, $mode)
    $k = ($r -replace ' [0-9.]+ms$', ''); $res[$k] = 1 + [int]$res[$k]
    if ($i -eq 0) { "  $mode first: $r" }
    Remove-Item -LiteralPath $t, $s, "$t.lnk" -Force -ea 0
  }
  "$mode : " + (($res.GetEnumerator() | % { "$($_.Key) x$($_.Value)" }) -join '; ')
}
