# Try ScriptKitty in a throwaway box (Linux + Docker, about 15 seconds)

    docker build -t sk-try https://github.com/getscriptkitty/scriptkitty-source.git#main:try
    docker run --rm -it --network none --cap-add SYS_ADMIN --cap-add DAC_READ_SEARCH --security-opt apparmor=unconfined --device /dev/loop-control --device-cgroup-rule 'b 7:* rwm' sk-try

You land in `~/shop`, a sample project. Run `fake-agent` (it deletes app/ db/ uploads/ and rewrites README.md), look, then `sk back 2m` and look again. `shop-check` compares every file byte for byte. `exit` throws the box away.

What the flags do: no host folder is mounted and there is no network. `~/shop` is a 256 MB disk image inside the box. ScriptKitty's real `install.sh` (from this repo) runs at boot. It watches whole disks with fanotify, which needs SYS_ADMIN; reopening a changed file needs DAC_READ_SEARCH; it and systemd mount things (AppArmor off); the loop rule lets the box attach its own disk image.

Be honest with yourself about trust: those powers are root-level on your machine for the program that holds them. In the box only ScriptKitty's service holds them; your shell and fake-agent do not. Read the code it runs at /opt/scriptkitty first if you like. Not tested yet on Docker Desktop (Mac/Windows) or SELinux hosts.

No Docker, or not on Linux? The same box opens in a GitHub codespace: [Open in GitHub Codespaces](https://codespaces.new/getscriptkitty/scriptkitty-source?quickstart=1). It runs on GitHub's machines, not yours, and uses the free Codespaces hours of your own GitHub account. See [CODESPACE.md](CODESPACE.md).
