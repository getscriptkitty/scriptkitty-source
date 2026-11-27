case "$(hostname)" in sk-*) ;; *) echo "not the sandbox"; exit 9;; esac
systemctl stop scriptkitty 2>/dev/null; sleep 1
systemctl is-active scriptkitty
df -T /home/bench | tail -1
timeout 170 python3 /root/leaseprobe.py /home/bench/leaseprobe 20000; echo "probe rc=$?"
