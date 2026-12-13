from pathlib import Path

base = Path(__file__).resolve().parents[1]
required_files = (
    "src/backend/modules/verification/infrastructure/github_review.py",
    "src/backend/modules/project/application/project_routing.py",
    "src/backend/modules/project/infrastructure/postgres_migrations/021_review_branch_revision.sql",
    "src/frontend/app/_modules/projects/release-branches.jsx",
)
for name in required_files:
    assert (base / name).is_file(), f"Missing release input: {name}"

for name in required_files[:2]:
    file = base / name
    compile(file.read_text(encoding="utf-8"), name, "exec")

print("Staging review pilot inputs and Python compilation passed")
