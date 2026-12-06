# ScriptKitty try-box: a throwaway Linux box with ScriptKitty running over a sample project.
# Build:  docker build -t sk-try https://github.com/getscriptkitty/scriptkitty-source.git#main:try
# Run:    see README.md (the run line, and what its flags let the box do)
FROM debian:trixie-slim
ENV container=docker LANG=C.UTF-8
# EXTRA_PKGS: empty for the plain box; .devcontainer/devcontainer.json adds what a codespace's editor needs.
ARG EXTRA_PKGS=""
RUN apt-get update \
 && apt-get install -y --no-install-recommends systemd systemd-sysv python3 e2fsprogs mount util-linux procps ca-certificates $EXTRA_PKGS \
 && rm -rf /var/lib/apt/lists/* \
 && find /etc/systemd/system /lib/systemd/system -path '*.wants/*' \( -name 'systemd-tmpfiles-*' -o -name 'getty*' -o -name 'systemd-logind*' -o -name 'apt-*' -o -name 'e2scrub*' -o -name 'fstrim*' -o -name 'dpkg-*' \) -delete
# ScriptKitty itself: the public source at SK_REF, unpacked untouched; install.sh runs from it at first boot.
ARG SK_REF=main
ARG SK_TARBALL=https://github.com/getscriptkitty/scriptkitty-source/archive/refs/heads/${SK_REF}.tar.gz
RUN python3 -c "import sys,urllib.request,tarfile,io; d=urllib.request.urlopen(sys.argv[1],timeout=120).read(); t=tarfile.open(fileobj=io.BytesIO(d)); top=t.getnames()[0].split('/')[0]; keep=[m for m in t.getmembers() if m.name.split('/')[1:2] and m.name.split('/')[1] in ('install.sh','skd','packaging','tools','LICENSE','NOTICE')]; t.extractall('/opt', members=keep, filter='data'); __import__('os').rename('/opt/'+top, '/opt/scriptkitty')" "$SK_TARBALL" \
 && test -x /opt/scriptkitty/install.sh
COPY box/ /
RUN python3 /usr/local/sbin/sk-try-seed /opt/shop-seed \
 && systemctl mask console-getty.service systemd-networkd-wait-online.service \
 && systemctl enable sk-try.service sk-shell.service \
 && chmod 755 /usr/local/bin/* /usr/local/sbin/*
STOPSIGNAL SIGRTMIN+3
CMD ["/usr/local/sbin/sk-try-init"]
