"""Create the hackathon demo accounts with RANDOM passwords (never hardcoded, never committed).
Credentials are written to data/app/demo_credentials.txt (mode 600, git-ignored).
  python -m scripts.seed_demo_users              # create missing demo users
  python -m scripts.seed_demo_users --if-empty   # only when the user table is empty (used by scripts/dev.sh)
  python -m scripts.seed_demo_users --reset      # new random passwords for all demo users"""
from __future__ import annotations

import argparse
import os
import sys

from backend.accounts.db import AppDB
from backend.accounts.service import AuthService
from config import get_settings

DEMO = [("admin", "admin", "Administrator"), ("manager", "manager", "Menecer"),
        ("production", "production", "İstehsal əməkdaşı"), ("sales", "sales", "Satış əməkdaşı")]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--if-empty", action="store_true")
    ap.add_argument("--reset", action="store_true")
    a = ap.parse_args()
    s = get_settings()
    auth = AuthService(AppDB(s.APP_DB_PATH), min_password=s.MIN_PASSWORD_LENGTH)
    if a.if_empty and auth.count_users() > 0:
        return 0
    existing = {u.username: u for u in auth.list_users()}
    lines = []
    for username, role, name in DEMO:
        pw = auth.generate_password()
        if username in existing and a.reset:
            auth.set_password(existing[username].id, pw)
        elif username in existing:
            continue
        else:
            auth.create_user(username, role, pw, f"{username}@asandtap.local", name)
        lines.append(f"{username}\t{role}\t{pw}")
    if lines:
        path = s.APP_DB_PATH.parent / "demo_credentials.txt"
        mode = "a" if path.exists() and not a.reset else "w"
        with open(path, mode, encoding="utf-8") as f:
            f.write("# username\trole\tpassword   (local demo accounts; generated randomly; do not commit)\n" if mode == "w" else "")
            f.write("\n".join(lines) + "\n")
        os.chmod(path, 0o600)
        print(f"{len(lines)} demo istifadəçi yaradıldı. Giriş məlumatları: {path}")
    else:
        print("Demo istifadəçilər artıq mövcuddur (parolu dəyişmək üçün --reset).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
