"""Подготовить независимую копию main для GitHub без контрольной книги и реального примера."""
import argparse
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOOK = "docs/ft/Проверка_эталонов_Форма-15.xlsx"
GUIDE = "stage1_demo/LABELING_GUIDE.md"
ORIGINAL = "7f2065e0c332af602fc31fe5d0fb8c3b72bfd457"


def git(folder, *args, data=None):
    return subprocess.check_output(["git", *args], cwd=folder, input=data)


def sanitized(blob):
    lines = blob.decode().splitlines(keepends=True)
    before, _, example = lines[64].partition("«")
    middle, _, tail = example.partition("«")
    _, end, after = tail.partition("»")
    if not end:
        raise ValueError("Изменился формат примера")
    lines[64] = before + "«" + middle + "«ИП Тестов Т.Т.»" + after
    return "".join(lines).encode()


def record(blob):
    return b"data %d\n" % len(blob) + blob


def tree(folder, commit):
    return dict(entry.split(b"\t", 1)[::-1] for entry in
                git(folder, "ls-tree", "-rz", commit).split(b"\0") if entry)


def export(destination):
    if git(ROOT, "status", "--porcelain") or git(ROOT, "branch", "--show-current") != b"main\n":
        raise RuntimeError("Нужна чистая локальная main")
    blob = git(ROOT, "cat-file", "blob", ORIGINAL)
    replacement = sanitized(blob)
    stream = git(ROOT, "fast-export", "main", "--", ".", ":(exclude)" + BOOK)
    if stream.count(record(blob)) != 1:
        raise RuntimeError("Не найден исходный пример в истории")
    destination.mkdir()
    git(destination, "init", "-q", "--initial-branch=main", "--object-format=sha1")
    git(destination, "fast-import", "--quiet", data=stream.replace(record(blob), record(replacement)))
    git(destination, "restore", "--source=HEAD", "--staged", "--worktree", "--", ".")
    public_blob = git(destination, "hash-object", "--stdin", data=replacement).strip()
    local, public = [git(p, "rev-list", "--reverse", "main").split() for p in (ROOT, destination)]
    for src, dst in zip(local, public, strict=True):
        expected = tree(ROOT, src)
        expected.pop(BOOK.encode(), None)
        if expected[GUIDE.encode()].endswith(ORIGINAL.encode()):
            expected[GUIDE.encode()] = b"100644 blob " + public_blob
        actual = tree(destination, dst)
        if actual != expected or any(p.lower().endswith(b".xlsx") for p in actual):
            raise RuntimeError("Несовпадение дерева или в истории есть XLSX")
        fmt = ("show", "-s", "--format=%an %ae %at %cn %ce %ct %B")
        if git(ROOT, *fmt, src) != git(destination, *fmt, dst):
            raise RuntimeError("Не совпадают автор, время или сообщение коммита")
    git(destination, "fsck", "--full")
    if git(destination, "status", "--porcelain"):
        raise RuntimeError("Копия содержит незакоммиченные изменения")
    print("Проверено коммитов", len(public), "SHA-1", public[-1].decode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="Новый подкаталог dist для локальной копии")
    name = parser.parse_args().name
    if not name or Path(name).name != name or name in (".", ".."):
        parser.error("Требуется имя каталога")
    (ROOT / "dist").mkdir(exist_ok=True)
    export(ROOT / "dist" / name)
