set -u
echo "---- apt-get upgrade (what unattended-upgrades was doing), then dpkg's own checks"
export DEBIAN_FRONTEND=noninteractive
apt-get -y -q -o Dpkg::Options::=--force-confold upgrade 2>&1 | tail -8; echo "upgrade exit ${PIPESTATUS[0]}"
apt-get -y -q -o Dpkg::Options::=--force-confold install --reinstall vim vim-common vim-tiny vim-runtime libkrb5-3 libkrb5support0 libk5crypto3 libgssapi-krb5-2 libcap2 libcap2-bin 2>&1 | tail -4; echo "reinstall exit ${PIPESTATUS[0]}"
dpkg --audit; echo "audit exit $?"
echo "dpkg --verify: $(dpkg --verify 2>/dev/null | wc -l) files differ from their package"
dpkg --verify 2>/dev/null | head -5
echo "status: $(grep -c '^Package:' /var/lib/dpkg/status) packages; not fully installed: $(dpkg -l | awk 'NR>5 && $1 != "ii"' | wc -l)"
apt-get -s upgrade 2>/dev/null | grep -c '^Inst'
