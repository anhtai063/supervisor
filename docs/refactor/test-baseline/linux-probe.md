# 0B · D1 — Năng lực Linux ngày 14/12/2026

**Đạt trong VM riêng.** Container ban đầu đáp ứng điều kiện namespace, thiếu cgroup v2. Thực hiện các phép dò bằng đúng hàm của checkout `c279f5cd023ec5d01800b42ec8391f633cc78a1e`, không chạy pytest trong phần dò.

## Điều kiện từ mã

- [Isolation](../../../tests/test_isolated_executor.py#L467) cần `network_isolation_available()`. [Loopback](../../../tests/test_isolated_executor.py#L492) còn cần `scoping_available()`, thất bại nếu thiếu khi bật `TEST_PREFLIGHT_REQUIRE_NAMESPACES`.
- [MP70](../../../tests/test_managed_workflow_e2e.py#L29) kiểm tra hai checkout khi chạy release-repositories, sau đó kiểm tra scope và network nếu strict, cuối cùng kiểm tra DSN. D1 không kết luận về hai checkout Tier B.
- [Cgroup](../../../tests/test_isolated_executor.py#L832) kiểm tra parent bằng `ExecutionPolicy` với 64 MiB và 16 PID. [Executor](../../../src/backend/modules/verification/infrastructure/isolated_executor.py#L151) tự dựng lệnh unshare, mount, pivot_root, setpriv và ip. Đây là phép dò điều kiện trước khi chạy, chưa chứng minh kết quả test giới hạn kernel.

## Vì sao cần VM

| Phép dò | Kết quả | Đánh giá |
|---|---|---|
| `docker inspect sup0b-linux --format '{{.Config.Image}} {{.HostConfig.Privileged}}'` | python:3.12-bookworm true | Đúng container privileged |
| `wsl.exe -l -v` | docker-desktop Running 2, chỉ một distro | Không có distro thử nghiệm khác |
| `docker exec sup0b-linux ip -V` | iproute2-6.1.0, libbpf 1.1.2 | Đạt |
| Chạy ba hàm namespace/scope dưới đây tại /repo/src/backend bằng /base/bin/python trong container | True True True | Đạt |
| `docker info --format '{{.CgroupVersion}}'` và `docker exec sup0b-linux cat /proc/self/cgroup` | 1, memory thuộc hierarchy 5 và pids thuộc 12 | Thiếu v2 cho hai controller |
| `e.cgroup_available(e.ExecutionPolicy(cgroup_parent="/sys/fs/cgroup", cgroup_memory_mb=64, cgroup_max_pids=16))` | False | Không đạt |
| `python -c 'import fcntl,os;print(fcntl.ioctl(os.open("/dev/kvm",2),0xae00))'` trong container | 12 | KVM dùng được |

VM chạy hoàn toàn trong container bằng QEMU 7.2.22. Không khởi động lại Docker Desktop hay sửa cấu hình WSL. Image nền `python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7`. Dùng `apt-get -y --no-install-recommends install qemu-system-x86 linux-image-cloud-amd64 initramfs-tools openssh-server tini`. Đĩa ext4 riêng từ Debian 12, sao chép /base, giải nén /tmp/src.tar vào /repo. Lần boot đầu thiếu /usr/sbin/tini, đã đặt liên kết tới /usr/bin/tini trong đĩa VM và boot lại. SSH chỉ chuyển tiếp qua 127.0.0.1:2222 trong container, dùng khóa tạm và pin host key.

| Bằng chứng | Kết quả |
|---|---|
| `git get-tar-commit-id </tmp/src.tar` | c279f5cd023ec5d01800b42ec8391f633cc78a1e |
| `sha256sum /tmp/src.tar` | 101543637a97d3ebda7e6098eb9a84e969523f590b4c16d534ae408fcf313ee5 |
| `find . -type f ! -path "*/__pycache__/*" -print0 \| sort -z \| xargs -0 sha256sum \| sha256sum` tại /repo ở hai phía | Đều là 2c0c4b2146bdbf583d4b670c996b395f101b801ab2f1df8de8e43851da6a6975 |
| `sha256sum /boot/vmlinuz-6.1.0-58-cloud-amd64` | 7adcd2c98c46cd06001dc3cc38690aea205b9a6ebcb1d5b1aec3a3ac9e146797 |

Lệnh khởi động trong container và các lệnh cấp quyền chạy riêng ở guest init.

```sh
qemu-system-x86_64 -nodefaults -machine accel=kvm -cpu host -smp 2 -m 2050 -display none -serial stdio -monitor none -no-reboot -nic user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:2222-:22 -kernel /boot/vmlinuz-* -initrd /boot/initrd.img-* -append 'console=ttyS0 quiet panic=2 root=/dev/vda rw init=/guest-init noresume net.ifnames=0 cgroup_no_v1=all' -drive file=/tmp/guest.ext4,if=virtio,format=raw

# guest-init
mount -t cgroup2 cgroup2 /sys/fs/cgroup
control=/sys/fs/cgroup
echo '+memory +pids' > "$control/cgroup.subtree_control"
delegated=$control/supervisor
mkdir "$delegated"
echo '+memory +pids' > "$delegated/cgroup.subtree_control"
mkdir "$delegated/runner" "$delegated/runs"
echo '+memory +pids' > "$delegated/runs/cgroup.subtree_control"
chown agent:agent "$delegated/cgroup.procs" "$delegated/runs" "$delegated/runs/cgroup.procs"
echo "$$" > "$delegated/runner/cgroup.procs"
```

## Dò trong VM

`docker exec sup0b-linux sh -c 'vm </tmp/probe'` chuyển đoạn sau qua SSH đến tài khoản agent. Wrapper đặt PATH với /base/bin đứng đầu và gán TEST_CGROUP_PARENT, TEST_PREFLIGHT_REQUIRE_NAMESPACES, PYTHONDONTWRITEBYTECODE. PostgreSQL dùng passfile riêng.

```sh
set -e
id
uname -r
git --version
python --version
ip -V
cd /repo/src/backend
python - <<'PY'
import modules.verification.infrastructure.isolated_executor as e
import os,subprocess,tempfile,psycopg
print("user_pid", e.namespaces_available(), "net", e.network_isolation_available(), "scope", e.scoping_available(), flush=True)
with tempfile.TemporaryDirectory() as d:
    os.mkdir(d+'/w')
    os.mkdir(d+'/s')
    subprocess.run(e._scope_prefix(e.Scope(d+'/w',d+'/s',d+'/r'),[],True,loopback=True)+['ip','-br','link'],check=True)
p = os.environ['TEST_CGROUP_PARENT']
print('parent',p,'W/X',os.access(p,os.W_OK|os.X_OK))
for n in ['cgroup.controllers','cgroup.subtree_control']:
    print(n,open(p+'/'+n).read().strip())
print("cgroup_available",e.cgroup_available(e.ExecutionPolicy(cgroup_parent=p,cgroup_memory_mb=64,cgroup_max_pids=16)),flush=True)
os.mkdir(p+'/probe')
for k,v in [('pids.max','16'),('memory.max','67108864')]:
    with open(p+'/probe/'+k,'w') as f: f.write(v)
    print(k, open(p+'/probe/'+k).read().strip())
subprocess.run(['bash','-c','echo $$ > "$TEST_CGROUP_PARENT/probe/cgroup.procs"; cat /proc/self/cgroup'],check=True)
os.rmdir(p+'/probe')
with psycopg.connect("host=sup0b-pg dbname=linux_test user=postgres connect_timeout=5") as c:
    print(c.execute('select current_database(),current_user').fetchone())
PY
```

| Phép dò trong đoạn lệnh | Đầu ra thực | Kết quả |
|---|---|---|
| id, uname, Git, Python, ip | uid=1000(agent) gid=1000(agent), 6.1.0-58-cloud-amd64, Git 2.39.5, Python 3.12.16, iproute2-6.1.0 | Đạt |
| namespaces_available | user_pid True | Đạt user và PID |
| network_isolation_available | net True | Đạt network |
| scoping_available | scope True | Đạt mount và private root |
| _scope_prefix với loopback | lo UNKNOWN 00:00:00:00:00:00 <LOOPBACK,UP,LOWER_UP> | Đạt, chỉ có lo và đã bật |
| os.access | parent /sys/fs/cgroup/supervisor/runs W/X True | Đạt quyền ghi và đi qua |
| controllers và subtree_control | memory pids ở cả hai | Đạt delegation |
| cgroup_available | True | Đạt guard test |
| Tạo leaf, ghi giới hạn, di chuyển PID con, xóa leaf | pids.max 16, memory.max 67108864, 0::/supervisor/runs/probe, exit 0 | Đạt |
| psycopg qua mạng VM tới sidecar | ('linux_test', 'postgres') | Đạt TCP và đúng DB thử nghiệm |

## Tier B — VM riêng sau khảo sát

Đã kiểm tra tiến trình, chạy `sync` và dừng QEMU cũ, giữ nguyên đĩa A. Tạo đĩa B từ cây staging ban đầu qua `mke2fs -q -t ext4 -F -d guestB /tmp/guestB.ext4`. Dùng cùng kernel, cgroup, tài khoản agent, /base và checkout. SSH chuyển tiếp cổng 2223 trên loopback của container. Truy cập bằng `docker exec -i sup0b-linux vmb`. Chỉ guest B có bản ghi hosts cho git-fixture.test, CA thử nghiệm và ngưỡng cổng không đặc quyền 443. Không sửa host Windows hay Docker Desktop.

CA EC P-256 tự ký có hạn 2 ngày, khóa ký chỉ tạo trong tmpfs và đã hủy sau khi cấp chứng thư server hạn 1 ngày, SAN DNS git-fixture.test, EKU serverAuth. CA được thêm vào bundle hệ thống của VM B. Thư mục /tmp/https-git do agent sở hữu, quyền 0700. Chứng thư server.crt và khóa server.key có quyền 0600. Không lưu bí mật trong báo cáo.

Phép dò `docker exec sup0b-linux sh -c 'vmb </tmp/checkb'` trả exit 0 trước khi khởi chạy server.

| Kiểm tra | Đầu ra |
|---|---|
| `id`, `python --version`, `git --version` | uid=1000(agent), Python 3.12.16, git version 2.39.5 |
| `getent hosts git-fixture.test` | 127.0.0.1 git-fixture.test |
| `cat /proc/sys/net/ipv4/ip_unprivileged_port_start` và `socket.bind(('git-fixture.test',443))` | 443, bind ('127.0.0.1', 443), sau đó đóng socket |
| `openssl verify -verify_hostname git-fixture.test /tmp/https-git/server.crt` | /tmp/https-git/server.crt: OK |
| `ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(...)` | TLS context OK |
| Cùng phép dò psycopg và hash /repo như trên | ('linux_test', 'postgres'), 2c0c4b2146bdbf583d4b670c996b395f101b801ab2f1df8de8e43851da6a6975 |

**Nhật ký điều phối.** Explorer linuxd1 sở hữu linux-probe.md, dựng và kiểm tra VM A và VM B. Agent chính nhận lệnh truy cập, phụ trách server, bundle và tự chạy baseline.
