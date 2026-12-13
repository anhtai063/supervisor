"""Preview or remove untracked Python artifacts in this Git checkout only."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Actually delete listed artifacts')
    parser.add_argument('--include-venv', action='store_true')
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    tracked = subprocess.check_output(['git', '-C', str(root), 'ls-files', '-z']).decode('utf-8').split('\0')
    tracked = {p for p in tracked if p}
    parents = {parent.as_posix() for p in tracked for parent in Path(p).parents}
    cache = {'__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.hypothesis', '.eggs', 'htmlcov'}
    protected = {'.git', 'node_modules', '.next', 'data', 'logs', 'frontend', 'frontend-admin'}
    candidates = []
    for folder, dirs, files in os.walk(root, topdown=True, followlinks=False):
        for name in dirs[:]:
            path = Path(folder) / name
            rel = path.relative_to(root).as_posix()
            if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & 1024 or name in protected:
                dirs.remove(name)
                continue
            is_venv = name in {'.venv', 'venv'}
            match = (name in cache or name.endswith('.egg-info') or rel in {'build', 'dist', 'src/build', 'src/dist', 'src/backend/build', 'src/backend/dist'}
                     or (is_venv and args.include_venv and (path / 'pyvenv.cfg').is_file()))
            if match and rel not in parents and rel not in tracked:
                candidates.append(path)
                dirs.remove(name)
            elif is_venv:
                dirs.remove(name)
        for name in files:
            path = Path(folder) / name
            rel = path.relative_to(root).as_posix()
            if (rel not in tracked and not path.is_symlink() and
                    (path.suffix in {'.pyc', '.pyo'} or name == '.coverage' or name.startswith('.coverage.'))):
                candidates.append(path)
    for path in candidates:
        print(path.relative_to(root))
        if args.apply:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
    print(f'{len(candidates)} artifacts; ' + ('removed' if args.apply else 'preview only'))


if __name__ == '__main__':
    main()
