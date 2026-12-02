#!/usr/bin/env python3
"""PreToolUse hook bảo vệ repo PhyRC 2027.

1. Chặn mọi chỉnh sửa vào file lõi của BTC (simulator, evaluator, cấu hình,
   luật thi) theo RULES.md mục 5 và AGENTS.md Điều 14.2.
2. Chặn lệnh Git nguy hiểm theo AGENTS.md Điều 11.

Đọc JSON của Claude Code từ stdin. Thoát mã 2 để chặn, thông báo ghi ra stderr
sẽ được trả về cho Claude. Thoát mã 0 để cho phép.
"""
import json
import os
import re
import sys

# Đường dẫn tương đối so với gốc repo. Thư mục kết thúc bằng "/".
PROTECTED = (
    "src/PhyRC_Sim/",
    "config/",
    "docs/competition/",
)

DANGEROUS_GIT = (
    (r"\bgit\b[^;&|]*\bpush\b[^;&|]*(--force\b|--force-with-lease\b|\s-f\b|\s\+\S)", "git push --force"),
    (r"\bgit\b[^;&|]*\breset\b[^;&|]*--hard\b", "git reset --hard"),
    (r"\bgit\b[^;&|]*\badd\b\s+(\.|-A|--all)(\s|$|;|&|\|)", "git add . / -A / --all"),
)

# Thao tác shell ghi/xóa tại chỗ: chặn nếu đoạn lệnh nhắc tới thư mục lõi.
INPLACE_WRITE = re.compile(
    r"(\bsed\s+[^|;&]*-i|\bperl\s+[^|;&]*-i|\btee\b|\bmv\b|\brm\b|\btruncate\b|\bchmod\b|"
    r"\bgit\s+(checkout|restore)\b|open\([^)]*['\"][wa])"
)
# cp/rsync/install chỉ bị chặn khi ĐÍCH nằm trong thư mục lõi (sao chép ra ngoài để nghiên cứu được phép).
COPY_CMD = re.compile(r"^\s*(sudo\s+)?(cp|rsync|install)\b")
REDIRECT = re.compile(r">{1,2}\s*([^\s;&|]+)")


def block(reason: str) -> None:
    print(f"[guard] CHẶN: {reason}", file=sys.stderr)
    sys.exit(2)


def repo_root() -> str:
    return os.path.realpath(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())


def protected_rel(path: str, root: str):
    if not path:
        return None
    full = os.path.realpath(os.path.join(root, path) if not os.path.isabs(path) else path)
    rel = os.path.relpath(full, root).replace(os.sep, "/")
    if rel.startswith(".."):
        return None
    for prefix in PROTECTED:
        if rel == prefix.rstrip("/") or rel.startswith(prefix):
            return rel
    return None


def mentions(seg: str, prefix: str, root: str) -> bool:
    """Đoạn lệnh có nhắc tới thư mục lõi như một đường dẫn (không khớp nhầm kiểu 'git config')."""
    name = re.escape(prefix.rstrip("/"))
    rel = r"(?:^|[\s'\"=(])(?:\./)?" + name + r"(?:/|[\s'\")]|$)"
    return bool(re.search(rel, seg)) or (root.rstrip("/") + "/" + prefix.rstrip("/")) in seg


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except Exception:
        sys.exit(0)
    tool = data.get("tool_name", "")
    tin = data.get("tool_input") or {}
    root = repo_root()

    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = tin.get("file_path") or tin.get("notebook_path") or ""
        rel = protected_rel(path, root)
        if rel:
            block(
                f"'{rel}' là file lõi của BTC (simulator/evaluator/cấu hình/luật thi). "
                "Không được sửa theo RULES.md mục 5 và AGENTS.md Điều 14.2. "
                "Nếu cần biến thể để nghiên cứu, tạo bản sao riêng có nhãn RESEARCH_ONLY ngoài các thư mục này."
            )
        sys.exit(0)

    if tool == "Bash":
        cmd = tin.get("command", "")
        for pattern, name in DANGEROUS_GIT:
            if re.search(pattern, cmd):
                block(f"lệnh '{name}' bị cấm theo AGENTS.md Điều 11. Chỉ chạy khi người dùng chỉ dẫn rõ và tự chạy.")
        for seg in re.split(r"&&|\|\||;|\||\n", cmd):
            hit = None
            for target in REDIRECT.findall(seg):
                hit = hit or protected_rel(target, root)
            if COPY_CMD.search(seg):
                tokens = seg.split()
                hit = hit or (protected_rel(tokens[-1], root) if tokens else None)
            elif INPLACE_WRITE.search(seg):
                for prefix in PROTECTED:
                    if mentions(seg, prefix, root):
                        hit = hit or prefix
            if hit:
                block(
                    f"lệnh shell có thể ghi/xóa '{hit}' (file lõi của BTC). "
                    "Theo RULES.md mục 5 và AGENTS.md Điều 14.2 không được sửa các file này. "
                    "Có thể sao chép ra ngoài thư mục lõi với nhãn RESEARCH_ONLY để nghiên cứu."
                )
    sys.exit(0)


if __name__ == "__main__":
    main()
