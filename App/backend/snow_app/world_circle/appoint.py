"""DB owner CLI. Never put the account email in argv or logs."""
from __future__ import annotations

import argparse
import sys
from getpass import getpass

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError

from ..accounts.keys import KeyRing, KeyRingError
from ..accounts.store import AccountError, AccountStore
from ..config import PublicSettings
from ..public_store import PublicStoreUnavailable
from .reviewer import owner_grant

MESSAGES = {
    "granted": "已核实当前站长具备世界圈管理资格。每次打开管理页仍需单独验证。",
    "unassigned": "该管理员没有世界圈管理资格。",
    "revoked": "已撤销世界圈管理资格。未改变管理员席位或反馈权限。",
}


def main(argv=None):
    parser = argparse.ArgumentParser(description="核对现任站长并管理独立的世界圈权限。")
    parser.add_argument("action", choices=("check", "grant", "revoke"), nargs="?", default="check")
    args = parser.parse_args(argv)
    if not sys.stdin.isatty():
        print("请从私有交互终端运行。")
        return 2
    try:
        settings = PublicSettings.from_environment()
        if not settings.database_url or not settings.account_keys:
            print("缺少数据库或账号密钥配置。")
            return 2
        email = getpass("请输入已核实的现任管理员邮箱（输入隐藏）　")
        if args.action != "check" and input(f"输入 {args.action} 确认本次变更　").strip() != args.action:
            print("已取消。")
            return 2
        engine = create_engine(settings.database_url, hide_parameters=True)
        try:
            outcome = owner_grant(
                AccountStore(engine, KeyRing(settings.account_keys)), email, action=args.action
            )
        finally:
            engine.dispose()
    except (KeyboardInterrupt, EOFError):
        print("已取消。")
        return 2
    except (AccountError, KeyRingError, PublicStoreUnavailable, SQLAlchemyError, ValueError, OSError):
        print("操作未确认。请核对现任管理员身份、账号密钥、迁移和数据库权限，再以 check 查询。")
        return 1
    print(MESSAGES[outcome])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
