#!/usr/bin/env bash
# Tạo repo mẫu để thử Supervisor GĐ B. Dùng: bash deploy/make_sample_repo.sh [THƯ_MỤC_GỐC]
# Kết quả: <gốc>/origin.git (bare, để Codex clone/push) và <gốc>/repo (clone cho Verifier = REPO_PATH).
set -euo pipefail
BASE="${1:-$HOME/sample}"
[ -e "$BASE" ] && { echo "$BASE đã tồn tại, xóa hoặc chọn thư mục khác" >&2; exit 1; }
mkdir -p "$BASE" && cd "$BASE"
git init -q --bare -b main origin.git
git clone -q origin.git seed 2>/dev/null
cd seed
git config user.name sample && git config user.email sample@example.com
cat > calc.py <<'PY'
def add(a, b):
    raise NotImplementedError
PY
cat > test_calc.py <<'PY'
import unittest

class Smoke(unittest.TestCase):
    def test_smoke(self):
        self.assertTrue(True)

if __name__ == "__main__":
    unittest.main()
PY
cat > TASKS.md <<'MD'
# Tasks
- [ ] Cài `add(a, b)` trong calc.py và thêm test cho nó vào test_calc.py. Tiêu chí: add(2, 3) == 5.
- [ ] Thêm `sub(a, b)` vào calc.py kèm test. Tiêu chí: sub(5, 3) == 2.
- [ ] Thêm `mul(a, b)` vào calc.py kèm test. Tiêu chí: mul(4, 3) == 12.
MD
git add -A && git commit -qm "init sample" && git push -q origin HEAD:main
cd .. && rm -rf seed
git clone -q origin.git repo
echo "Xong."
echo "  REPO_PATH=$BASE/repo"
echo "  TEST_CMD=python3 -m unittest discover -v"
echo "  Codex clone từ: <user>@<ip-tailscale>:$BASE/origin.git"
