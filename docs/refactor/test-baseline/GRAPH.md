# Đồ thị import tĩnh

Quét Import/ImportFrom ở mọi scope, kể cả trong hàm, chuẩn hóa import tương đối, hai gốc Python và tên package CLI/Connector. Cạnh là import trực tiếp giữa hai chủ khác nhau. Cho phép theo thứ tự tầng và ngoại lệ ở tests/test_architecture.py:82–89. Cột cuối chỉ nêu cạnh không được phép theo luật hiện hành. Không thực thi import động.

| Chủ | File trong map | Lớp có mã Python (số file) | Có thể phụ thuộc | Thực tế | Vượt |
|---|---:|---|---|---|---|
| platform | 3 | gốc (3) | — | — | — |
| policy | 4 | domain (4) | platform | — | — |
| access | 13 | application (2), domain (3), infrastructure (5), interface (3) | platform, policy | — | — |
| project | 15 | application (3), domain (2), infrastructure (8), interface (2) | access, platform, policy | access, platform | — |
| verification | 21 | application (7), domain (2), infrastructure (12) | access, platform, policy, project | platform, policy, project | — |
| workflow | 5 | application (2), domain (1), infrastructure (2) | access, platform, policy, project, verification | policy, project, verification | — |
| onboarding | 16 | application (5), domain (2), infrastructure (6), interface (3) | access, platform, policy, project, verification, workflow | access, platform, policy, project, workflow | — |
| ops | 3 | infrastructure (3) | platform, policy | — | — |
| bootstrap | 23 | infrastructure (9), interface (9) | access, onboarding, platform, policy, project, verification, workflow | access, onboarding, platform, policy, project, verification, workflow | — |
| reviewer | 2 | — | — | — | — |
| connector | 8 | — | — | — | — |

113 file Python trong src theo bộ lọc cổng, 113 mục map. Chênh lệch tên file: —. Có 20 cạnh phân biệt. Số import backend.modules.* trong src và tests: 0. Không kết luận về module nạp qua chuỗi.

Bootstrap còn sở hữu các launcher, modules/__init__ và mcp_tool/tools. Connector gồm cả CLI. Bốn lớp chuẩn là domain, application, infrastructure, interface. Lớp vắng trong cột thứ ba không có file Python tương ứng. [Chi tiết cạnh](source-edges.csv) · [Import test](test-imports.csv) · [Tên nhập qua trung gian](reexports.csv).
