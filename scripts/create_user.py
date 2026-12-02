"""Create a local user.  The password is never put on the command line:
  python -m scripts.create_user --username ayten --role production            # prompts securely
  python -m scripts.create_user --username ayten --role sales --generate      # prints a generated password once
  ASANDTAP_NEW_PASSWORD=... python -m scripts.create_user --username x --role admin --password-env ASANDTAP_NEW_PASSWORD"""
from __future__ import annotations

import argparse
import getpass
import os
import sys

from backend.accounts.db import AppDB
from backend.accounts.service import AuthError, AuthService
from config import get_settings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--username", required=True)
    ap.add_argument("--role", required=True)
    ap.add_argument("--email")
    ap.add_argument("--display-name", default="")
    ap.add_argument("--generate", action="store_true")
    ap.add_argument("--password-env")
    a = ap.parse_args()
    s = get_settings()
    auth = AuthService(AppDB(s.APP_DB_PATH), min_password=s.MIN_PASSWORD_LENGTH)
    if a.generate:
        pw = auth.generate_password()
    elif a.password_env:
        pw = os.environ.get(a.password_env, "")
    else:
        pw = getpass.getpass("Parol: ")
        if pw != getpass.getpass("Parol (təkrar): "):
            print("Parollar uyğun gəlmir", file=sys.stderr)
            return 1
    try:
        u = auth.create_user(a.username, a.role, pw, a.email, a.display_name)
    except AuthError as e:
        print(f"XƏTA: {e}", file=sys.stderr)
        return 1
    print(f"İstifadəçi yaradıldı: {u.username} (rol: {u.role})")
    if a.generate:
        print(f"Yaradılmış parol (bir dəfə göstərilir): {pw}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
