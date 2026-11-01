#!/usr/bin/env python3
"""双 fork + setsid 守护化：把子进程彻底移出当前会话/进程组，避免被工具调用结束时连带回收。

用法:
  python3 scripts/daemonize.py <cmd...>            原样环境守护化
  python3 scripts/daemonize.py --clean <cmd...>    剥离 WorkBuddy 沙箱注入后守护化

--clean 会删掉这些环境变量：
  NODE_OPTIONS / PYTHONPATH        （会强制加载 node shim / sitecustomize.py，
                                    文件操作被路由到 broker unix socket）
  CODEBUDDY_* / TOYBOX_* / CLAUDE_*（broker 地址等沙箱内部变量）
  HTTP_PROXY / HTTPS_PROXY / ALL_PROXY（本机代理，长跑服务不需要）
并把 PATH 里 WorkBuddy 注入的 shim 目录去掉（保留真实运行时目录）。
前后端这类要长期存活的 dev server 一律用 --clean 起，
否则工具调用一结束 broker 就死，socket 变僵尸，
Vite 读个 index.html 都 ECONNREFUSED（首页 500）。
"""
import os
import sys

DROP_EXACT = {
    "NODE_OPTIONS",
    "PYTHONPATH",
    "PYTHONHOME",
    "PYTHONSTARTUP",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
}
DROP_PREFIXES = ("CODEBUDDY_", "TOYBOX_", "CLAUDE_", "GENIE_")


def clean_env() -> dict:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in DROP_EXACT and not k.startswith(DROP_PREFIXES)
    }
    # PATH 只剔除 WorkBuddy 注入的 shim 目录，真实运行时（.workbuddy/binaries）保留
    kept = [p for p in env.get("PATH", "").split(os.pathsep) if "WorkBuddy.app" not in p]
    env["PATH"] = os.pathsep.join(kept)
    env["NO_PROXY"] = "*"
    env["no_proxy"] = "*"
    return env


def daemonize() -> None:
    # 第一次 fork：让调用方（工具 shell）认为命令已结束
    if os.fork() > 0:
        os._exit(0)
    os.setsid()  # 新会话，脱离原进程组
    # 第二次 fork：放弃会话首领身份，防止再 acquiring 控制终端
    if os.fork() > 0:
        os._exit(0)

    # 标准流重定向到 /dev/null，避免读写已关闭的管道
    devnull = os.open(os.devnull, os.O_RDWR)
    os.dup2(devnull, 0)
    os.dup2(devnull, 1)
    os.dup2(devnull, 2)


def main() -> None:
    args = sys.argv[1:]
    clean = False
    if args and args[0] == "--clean":
        clean = True
        args = args[1:]
    if not args:
        sys.exit(__doc__)

    env = clean_env() if clean else None
    daemonize()

    if env is None:
        os.execvp(args[0], args)
    else:
        os.execvpe(args[0], args, env)


if __name__ == "__main__":
    main()
