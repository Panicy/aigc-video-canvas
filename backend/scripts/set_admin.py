"""设置管理员账号（可反复执行，幂等）。

    uv run python scripts/set_admin.py                     # 默认 admin / 123456
    uv run python scripts/set_admin.py --account root --password abcd1234

行为：
1. 优先找同账号用户；找不到则把现有任意 admin 用户改名（保留其项目/PAT/积分）；
   都没有才新建。
2. 重置密码、确保 role=admin、is_active=True。
3. 积分账户不存在则建；余额为 0 时给一笔初始额度（默认 10000）。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.db.session import dispose, session_scope  # noqa: E402
from app.domain.models.user import AppUser  # noqa: E402
from app.domain.services import billing_service  # noqa: E402
from app.utils.security import hash_password  # noqa: E402


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--account", default="admin", help="登录账号（登录框里填这个）")
    parser.add_argument("--password", default="123456")
    parser.add_argument("--display-name", default="管理员")
    parser.add_argument("--points", type=int, default=10000, help="余额为 0 时的初始积分")
    args = parser.parse_args()

    account = args.account.strip().lower()

    async with session_scope() as session:
        user = await session.scalar(select(AppUser).where(AppUser.email == account))
        action = "更新"

        if user is None:
            user = await session.scalar(
                select(AppUser).where(AppUser.role == "admin").order_by(AppUser.created_at)
            )
            if user is not None:
                action = f"改名（原 {user.email}）"

        if user is None:
            user = AppUser(
                email=account,
                password_hash=hash_password(args.password),
                display_name=args.display_name,
                role="admin",
                is_active=True,
            )
            session.add(user)
            await session.flush()
            action = "新建"
        else:
            user.email = account
            user.password_hash = hash_password(args.password)
            user.role = "admin"
            user.is_active = True
            if args.display_name and args.display_name != "管理员":
                user.display_name = args.display_name
            await session.flush()

        account_row = await billing_service.ensure_account(session, user.id)
        granted = 0
        if account_row.available == 0 and args.points > 0:
            await billing_service.recharge(
                session,
                user.id,
                args.points,
                note="管理员账号初始额度",
                idempotency_key=f"seed-admin-{user.id}",
            )
            granted = args.points

        await session.flush()
        print(f"{action}成功")
        print(f"  账号   {account}")
        print(f"  密码   {args.password}")
        print(f"  昵称   {user.display_name}   角色 {user.role}   id {user.id}")
        print(f"  积分   {account_row.available + granted}" + (f"（本次发放 {granted}）" if granted else ""))

    await dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
