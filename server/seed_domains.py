"""Script CLI nạp danh sách tên miền vào bảng `domain_categories` (ví dụ danh sách web người lớn/độc hại).

Cách dùng:
    python server/seed_domains.py --file domains.txt --category inappropriate
    python server/seed_domains.py --seed-defaults
"""

import argparse
import csv
import re
import sys
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from sqlalchemy.dialects.sqlite import insert

from app.categories import CATEGORIES
from app.database import Base, SessionLocal, engine, run_migrations
from app.models import DomainCategory
from app.security import normalize_second_level_domain
from app.services import seed_domain_categories


def load_domains_from_file(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    tokens = []
    if path.suffix.lower() == ".csv":
        for row in csv.reader(text.splitlines()):
            for cell in row:
                tokens.extend(re.split(r"[\s;]+", cell.strip()))
    else:
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            tokens.extend(re.split(r"[\s,;]+", line))
    domains = []
    seen = set()
    for token in tokens:
        sld = normalize_second_level_domain(token)
        if sld and sld not in seen:
            seen.add(sld)
            domains.append(sld)
    return domains


def import_domains(domains: list[str], category: str, overwrite: bool = False) -> int:
    if category == "uncategorized":
        category = "unclassified"
    if category not in CATEGORIES:
        raise ValueError(f"Nhóm không hợp lệ: {category}. Chọn một trong: {', '.join(CATEGORIES)}")
    Base.metadata.create_all(bind=engine)
    run_migrations()
    rows = [{"domain": d, "category": category, "is_seed": False} for d in domains]
    affected = 0
    with SessionLocal() as db:
        for idx in range(0, len(rows), 500):
            chunk = rows[idx:idx + 500]
            stmt = insert(DomainCategory).values(chunk)
            if overwrite:
                stmt = stmt.on_conflict_do_update(
                    index_elements=[DomainCategory.domain],
                    set_={"category": stmt.excluded.category, "is_seed": False},
                )
            else:
                stmt = stmt.on_conflict_do_nothing(index_elements=[DomainCategory.domain])
            affected += db.execute(stmt).rowcount or 0
        db.commit()
    return affected


def main() -> int:
    parser = argparse.ArgumentParser(description="Nạp danh sách tên miền vào cơ sở dữ liệu OGK")
    parser.add_argument("--file", type=Path, help="Đường dẫn file .txt hoặc .csv chứa danh sách tên miền")
    parser.add_argument("--category", default="inappropriate", help="Nhóm phân loại (mặc định: inappropriate)")
    parser.add_argument("--overwrite", action="store_true", help="Ghi đè nhóm nếu tên miền đã tồn tại")
    parser.add_argument("--seed-defaults", action="store_true", help="Nạp lại danh mục mặc định từ blocklist.json")
    args = parser.parse_args()

    Base.metadata.create_all(bind=engine)
    run_migrations()

    if args.seed_defaults:
        with SessionLocal() as db:
            added = seed_domain_categories(db)
            db.commit()
        print(f"[OK] Đã nạp {added} tên miền mặc định từ blocklist.json.")

    if args.file:
        if not args.file.exists():
            print(f"[LOI] Không tìm thấy file: {args.file}", file=sys.stderr)
            return 1
        domains = load_domains_from_file(args.file)
        added = import_domains(domains, args.category, overwrite=args.overwrite)
        print(f"[OK] Đã nạp {added}/{len(domains)} tên miền hợp lệ vào nhóm '{args.category}'.")

    if not args.seed_defaults and not args.file:
        parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
