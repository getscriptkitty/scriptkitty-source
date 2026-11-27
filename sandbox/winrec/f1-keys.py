r"""Item 11 (1): ScriptKitty's own key (win.py (skd/win.py in the repo; installed flat) _NtAt.key: FileIdInfo as '%x-%x') against os.stat's st_dev/st_ino as
Platform uses it ('%x-%x'). Run on the VM with the installed Python: python f1-keys.py"""
import os, sys
sys.path.insert(0, r'C:\Program Files\ScriptKitty')
import win
at = win._NtAt()
eq = ne = 0
for folder in (r'C:\Users\dev\proj', r'D:\proj'):
    root = at.root(folder, ro=True)
    for name in sorted(os.listdir(folder))[:10]:
        kind, h = at.meta(root, name)
        a, size = at.key(h)
        at.close(h)
        st = os.stat(os.path.join(folder, name))
        b = '%x-%x' % (st.st_dev, st.st_ino)
        ok = a == b
        eq += ok; ne += (not ok)
        print('%-8s %-16s fileid=%s stat=%s size=%s/%s' % ('equal' if ok else 'UNEQUAL', os.path.join(folder, name)[-22:], a, b, size, st.st_size))
    at.close(root)
print('equal', eq, 'unequal', ne)
