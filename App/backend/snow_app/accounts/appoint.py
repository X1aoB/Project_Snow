"""Name the site's only admin account. Runs on the server, with the database owner's connection and the account keys:

    python -m backend.snow_app.accounts.appoint someone@example.com

The account has to exist already. Whoever held the seat before becomes an ordinary user.
"""
from __future__ import annotations

import sys

from sqlalchemy import create_engine

from ..config import PublicSettings
from ..public_store import PublicStoreUnavailable
from .keys import KeyRing
from .store import AccountError, AccountStore

_PROBLEMS = {"account_missing": "没有这个账号，请先在网站上用它登录一次。", "email_invalid": "邮箱格式不对。",
             "username_invalid": "用户名格式不对。"}


def main(arguments: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if arguments is None else arguments
    if len(arguments) != 1:
        print("用法：python -m backend.snow_app.accounts.appoint <邮箱或用户名>")
        return 2
    settings = PublicSettings.from_environment()
    if not settings.database_url or not settings.account_keys:
        print("缺少数据库连接或账号密钥。")
        return 2
    engine = create_engine(settings.database_url)
    try:
        AccountStore(engine, KeyRing(settings.account_keys)).appoint(arguments[0])
    except AccountError as exc:
        print(_PROBLEMS.get(exc.code, exc.code))
        return 1
    except PublicStoreUnavailable:
        print("数据库拒绝了这次修改。要用库主的连接，网站自己的数据库账号没有这个权限。")
        return 1
    finally:
        engine.dispose()
    print("已设为管理员。重新打开网站后，「我的」里会出现「管理后台」。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
