# 0B · D2 — PostgreSQL 16

Ngày 14/12/2026. Kiểm tra kết nối độc lập trước baseline. Cả hai kết nối TCP trả đúng tên DB riêng có hậu tố `_test`. Hai DB dùng chung instance PostgreSQL 16.15 dành cho khảo sát, tài khoản `postgres`. Không đưa thông tin xác thực vào DSN trong báo cáo.

| Nguồn | Đích TCP | Client kiểm tra kết nối | SQL trả về (DB, role, phiên bản, cổng server) |
|---|---|---|---|
| Windows 11 build 26300 | 127.0.0.1:62641 | py -3.14, psycopg 3.3.9 | win_test, postgres, 16.15, 5432 |
| sup0b-linux | sup0b-pg:5432 | /base/bin/python 3.12, psycopg 3.3.10 | linux_test, postgres, 16.15, 5432 |

Phiên bản Python ở bảng là client dò SQL. Xem metadata từng lượt để biết interpreter thực thi pytest.

## Lệnh xác minh

```powershell
docker port sup0b-pg
docker image inspect -f '{{json .RepoDigests}}' postgres:16-alpine python:3.12-bookworm
docker inspect -f '{{.Config.Image}} {{.Image}}' sup0b-pg sup0b-linux
docker exec sup0b-linux stat -c '%a %U %n' /tmp/pgpass /root/.pgpass
docker exec sup0b-linux /base/bin/python -c 'import psycopg; db=psycopg.connect(host="sup0b-pg",port=5432,user="postgres",dbname="linux_test",connect_timeout=5); print(db.execute("SELECT current_database(), current_user, version(), inet_server_port()").fetchone()); db.close()'
```

Windows dùng `py -3.14 - $secret` với tham số là **đường dẫn** tệp mật khẩu tạm ngoài repo. Nội dung stdin đã chạy

```python
import sys,psycopg,pathlib,platform
print(platform.platform())
db=psycopg.connect(host="127.0.0.1",port=62641,user="postgres",dbname="win_test",password=pathlib.Path(sys.argv[1]).read_text().strip(),connect_timeout=5)
print(db.execute("SELECT current_database(), current_user, version(), inet_server_port()").fetchone())
db.close()
```

Kết quả Docker

```text
5432/tcp -> 127.0.0.1:62641
postgres@sha256:cf78e76683b9ca8c5733cbbdce6c9262b45b6767934dd0a95e671f9a0fc20685
python@sha256:d1f53c761efb83cc3c238a8ee02e85384c7482f2b282fcbc817e5a38e3d55cd7
postgres:16-alpine sha256:75f5a96988cdf694a215073c3e9c001b706b371e2f94df3967f2efdec2787f6b
python:3.12-bookworm sha256:e42e087de056a377bf5a86d7232f81772108ed6a277ec716e7903617be331eb1
600 root /tmp/pgpass
600 root /root/.pgpass
```

Tệp pgpass được tạo riêng trong container qua stdin, umask 077, chỉ khớp host, cổng, DB và role của linux_test. Bản /root/.pgpass được libpq đọc tự động. Nếu chạy bằng user khác, phải cấp tệp mode 0600 cho đúng user.

## Nhật ký điều phối

Agent dbverify phụ trách xác minh TCP, quyền tệp và tài liệu này. Agent chính phụ trách kiểm chứng lại qua các lượt chạy baseline.
