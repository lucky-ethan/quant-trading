#!/usr/bin/env python3
"""环境自检（doctor）

装完先跑这个，它会逐项告诉你：缺什么、怎么修。

    python3 doctor.py            # 完整检查
    python3 doctor.py --quick    # 跳过网络请求（更快）
    python3 doctor.py --json     # 机器可读输出

检查项：
  1. Python 版本（需 3.10+，因为用了 `X | None` 语法和 zoneinfo）
  2. 第三方依赖（pandas / numpy）—— 只有这两个是必需的
  3. Longbridge CLI 是否安装
  4. Longbridge 是否已登录（token 有效）
  5. Longbridge 能否取到数据（实际请求一次）
  6. 六个 skill 目录是否齐全（core / signals / portfolio / research / workflow / history）
  7. 各 skill 的 bootstrap 能否正确加载依赖
  8. 配置文件是否就绪（缺的会给出生成命令）
  9. WorkBuddy 自定义 MCP（可选补充源：金十 / Finnhub）—— 只报是否已配置，不打印密钥
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
SKILL_DIR = HERE.parent.parent             # .../quant-workflow
SKILLS_ROOT = SKILL_DIR.parent             # 六个目录的父目录（任意位置）

OK, WARN, FAIL = "✅", "⚠️", "❌"
results: list[dict] = []
_seen_fix: set[str] = set()
SILENT = False          # 测试时置 True，避免污染输出


def add(name: str, status: str, detail: str = "", fix: str = ""):
    results.append({"name": name, "status": status, "detail": detail, "fix": fix})
    if SILENT:
        return
    mark = {"ok": OK, "warn": WARN, "fail": FAIL}[status]
    print(f"{mark} {name}" + (f"：{detail}" if detail else ""))
    if fix and status != "ok":
        # 同一段修复说明只打印一次，避免刷屏
        if fix in _seen_fix:
            print("     → （修复方式同上）")
            return
        _seen_fix.add(fix)
        for line in fix.strip().split("\n"):
            print(f"     → {line}")


def fix_hint() -> str:
    """返回所有需修复项的去重清单（用于结尾汇总）。"""
    seen, out = set(), []
    for r in results:
        if r["status"] != "fail" or not r["fix"] or r["fix"] in seen:
            continue
        seen.add(r["fix"])
        out.append((r["name"], r["fix"]))
    return out


# ---------------------------------------------------------------- 1. Python

def check_python():
    v = sys.version_info
    ver = f"{v.major}.{v.minor}.{v.micro}"
    if v >= (3, 10):
        add("Python 版本", "ok", ver)
        return True
    if v >= (3, 9):
        add("Python 版本", "fail", f"{ver}（需 3.10+）",
            "本项目使用了 `X | None` 类型语法与 zoneinfo。\n"
            "macOS: brew install python@3.12\n"
            "或使用 pyenv: pyenv install 3.12 && pyenv global 3.12")
    else:
        add("Python 版本", "fail", f"{ver}（需 3.10+）",
            "版本过低，请升级：https://www.python.org/downloads/")
    return False


# ---------------------------------------------------------------- 2. 依赖

def check_deps():
    need = {"pandas": "pandas", "numpy": "numpy"}
    missing = []
    for mod, pkg in need.items():
        try:
            m = __import__(mod)
            ver = getattr(m, "__version__", "?")
            add(f"依赖 {mod}", "ok", ver)
        except ImportError:
            missing.append(pkg)
            add(f"依赖 {mod}", "fail", "未安装", f"pip install {pkg}")
    if missing:
        return False
    # 可选依赖提示（不阻断）
    for mod in ("requests", "yaml", "scipy"):
        try:
            __import__(mod)
        except ImportError:
            pass        # 未安装也不影响，本项目核心不依赖
    return True


# ---------------------------------------------------------------- 3-4. Longbridge

def check_longbridge_cli():
    exe = shutil.which("longbridge")
    if exe:
        try:
            out = subprocess.run([exe, "--version"], capture_output=True,
                                 text=True, timeout=15)
            ver = (out.stdout or out.stderr).strip().split("\n")[0][:60]
            add("Longbridge CLI", "ok", f"{exe}｜{ver}")
        except Exception as e:
            add("Longbridge CLI", "warn", f"已找到但无法执行：{type(e).__name__}",
                "尝试重装：brew install longbridge/tap/longbridge")
        return True
    add("Longbridge CLI", "fail", "未安装（取不到任何行情数据）",
        "macOS/Linux:\n"
        "  brew install longbridge/tap/longbridge\n"
        "官方文档: https://open.longbridge.cn/docs/cli\n"
        "Windows: 见官方安装包")
    return False


def check_longbridge_auth():
    exe = shutil.which("longbridge")
    if not exe:
        add("Longbridge 登录状态", "fail", "跳过（CLI 未安装）")
        return False
    try:
        r = subprocess.run([exe, "check"], capture_output=True, text=True,
                           timeout=30)
        text = (r.stdout or "") + (r.stderr or "")
        low = text.lower()
        if r.returncode == 0 and ("ok" in low or "valid" in low or "success" in low
                                  or "connected" in low):
            add("Longbridge 登录状态", "ok", "token 有效")
            return True
        if "expired" in low or "unauthor" in low or "login" in low or "auth" in low:
            add("Longbridge 登录状态", "fail", "未登录或 token 过期",
                "运行：longbridge auth\n（会打开浏览器完成 OAuth 授权）")
            return False
        add("Longbridge 登录状态", "warn", text.strip()[:80] or "返回不明",
            "若后续取数失败，试：longbridge auth")
        return False
    except subprocess.TimeoutExpired:
        add("Longbridge 登录状态", "warn", "检查超时（网络问题？）")
        return False
    except Exception as e:
        add("Longbridge 登录状态", "warn", f"{type(e).__name__}: {e}")
        return False


def check_data_access(quick: bool = False):
    if quick:
        add("行情数据连通", "warn", "已跳过（--quick）")
        return True
    exe = shutil.which("longbridge")
    if not exe:
        add("行情数据连通", "fail", "跳过（CLI 未安装）")
        return False
    try:
        r = subprocess.run([exe, "quote", "AAPL.US", "--format", "json"],
                           capture_output=True, text=True, timeout=45)
        if r.returncode == 0 and r.stdout.strip():
            try:
                d = json.loads(r.stdout)
                row = d[0] if isinstance(d, list) else d
                px = row.get("last") or row.get("prev_close")
                add("行情数据连通", "ok", f"AAPL.US = {px}")
                return True
            except Exception:
                add("行情数据连通", "ok", "返回数据（格式未解析）")
                return True
        err = ((r.stderr or "") + (r.stdout or "")).strip()[:100]
        add("行情数据连通", "fail", err or "无返回",
            "常见原因：\n"
            "  1. 未登录 → longbridge auth\n"
            "  2. 无行情权限 → 在长桥 App 内订阅对应市场行情\n"
            "  3. 网络被墙 → 检查代理设置")
        return False
    except subprocess.TimeoutExpired:
        add("行情数据连通", "fail", "请求超时",
            "检查网络，或换用其他网络环境")
        return False


# ---------------------------------------------------------------- 6. skill 完整性

REQUIRED = ["core", "signals", "portfolio", "research", "workflow", "history"]


def check_skills():
    missing = []
    for name in REQUIRED:
        d = SKILLS_ROOT / f"quant-{name}"
        if d.exists() and (d / "scripts").exists():
            n = len(list((d / "scripts").glob("*.py")))
            add(f"skill: quant-{name}", "ok", f"{n} 个脚本")
        else:
            missing.append(name)
            add(f"skill: quant-{name}", "fail", "目录或 scripts/ 缺失",
                "六个 quant-* 目录必须平级放在同一位置，例如：\n"
                + "\n".join(f"  <任意目录>/quant-{m}" for m in REQUIRED)
                + "\n若已放在别处，用环境变量指定父目录：\n"
                "  export QUANT_SKILLS_ROOT=/path/to/parent")
    return not missing


def check_bootstrap():
    try:
        sys.path.insert(0, str(SKILL_DIR / "scripts"))
        import _bootstrap
        loaded = _bootstrap.ensure_paths("workflow", SKILL_DIR)
        try:
            _root = _bootstrap.find_root(SKILL_DIR)
            _want = len(_bootstrap._chain("workflow", _bootstrap._load_deps(_root)))
        except Exception:  # noqa: BLE001
            _want = 5
        if len(loaded) == _want:
            add("跨 skill 依赖加载", "ok", " / ".join(loaded))
            return True
        add("跨 skill 依赖加载", "warn",
            f"只加载了 {len(loaded)}/{_want}：{loaded}",
            "确认六个 quant-* 目录在同一父目录下且以 quant- 开头；\n"
            "或显式指定：export QUANT_SKILLS_ROOT=/path/to/parent")
        return False
    except Exception as e:
        add("跨 skill 依赖加载", "fail", f"{type(e).__name__}: {e}",
            "确认 _bootstrap.py 存在于 core/scripts/")
        return False


# ---------------------------------------------------------------- 8. 配置

def check_configs():
    checks = [
        ("市场配置", SKILLS_ROOT / "quant-core" / "config" / "markets",
         "us.json/cn.json/hk.json 缺失 → 从仓库重新拷贝 config/markets/"),
        ("依赖表", SKILLS_ROOT / "quant-core" / "config" / "_deps.json",
         "缺失会导致跨 skill 加载失败"),
        ("红旗词典", SKILLS_ROOT / "quant-signals" / "config" / "news_flags.json",
         "缺失会自动生成默认词典"),
        ("选股配置", SKILLS_ROOT / "quant-research" / "config" / "screener.json",
         "缺失会自动生成默认配置"),
        ("标的池", SKILLS_ROOT / "quant-workflow" / "config" / "universe.json",
         "缺失则无法跑日报"),
    ]
    ok = True
    for name, path, fix in checks:
        if path.exists():
            add(f"配置 {name}", "ok", str(path.name))
        else:
            ok = False
            add(f"配置 {name}", "fail", "缺失", fix)

    # 持仓文件：缺失是正常的（首次使用）
    pos = SKILLS_ROOT / "quant-portfolio" / "config" / "positions.json"
    if pos.exists():
        try:
            data = json.loads(pos.read_text(encoding="utf-8"))
            n = len(data.get("positions", []))
            add("持仓文件", "ok", f"{n} 个持仓（本地文件，勿提交）")
        except Exception:
            add("持仓文件", "warn", "格式错误", "删除后重新用 --add 添加")
    else:
        ex = pos.with_suffix(".json.example")
        add("持仓文件", "warn", "尚无持仓记录（首次使用正常）",
            f"cp {ex} {pos}\n然后编辑，或用：python3 portfolio.py --add AAPL.US:10:180")
    return ok


# ---------------------------------------------------------------- 9. MCP（可选补充源）

def mcp_overview(path: Path | None = None) -> dict:
    """读取 WorkBuddy 自定义 MCP 配置的摘要。

    只报告「有没有配置 / 鉴权字段是否非空」，**绝不返回任何密钥值**。
    """
    p = Path(path).expanduser() if path else Path.home() / ".workbuddy" / "mcp.json"
    out: dict = {"path": str(p), "exists": p.exists(), "error": "", "servers": {}}
    if not p.exists():
        return out
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        out["error"] = f"JSON 解析失败（{type(e).__name__}）"
        return out
    for name, cfg in (data.get("mcpServers") or {}).items():
        if not isinstance(cfg, dict):
            continue
        env = cfg.get("env") if isinstance(cfg.get("env"), dict) else {}
        hdr = cfg.get("headers") if isinstance(cfg.get("headers"), dict) else {}
        url = str(cfg.get("url") or cfg.get("serverUrl") or "")
        out["servers"][str(name)] = {
            "type": cfg.get("type") or ("http" if url else "stdio"),
            "url": url,
            "command": str(cfg.get("command") or ""),
            "args": [str(a) for a in (cfg.get("args") or [])],
            "has_auth": any(bool(v) for v in hdr.values())
                        or bool(env.get("FINNHUB_API_KEY") or env.get("JIN10_TOKEN")),
        }
    return out


def _node_major(cmd: str) -> int | None:
    """返回 node 可执行文件的主版本号；不是 node 或跑不起来返回 None。"""
    try:
        r = subprocess.run([cmd, "-v"], capture_output=True, text=True, timeout=8)
        v = (r.stdout or "").strip().lstrip("v")
        return int(v.split(".")[0]) if v else None
    except Exception:  # noqa: BLE001
        return None


def check_mcp(mcp_path: Path | None = None):
    """可选补充源：金十 MCP（远程 HTTP）与 Finnhub MCP（本地 stdio）。缺失只 warn，不 fail。"""
    ov = mcp_overview(mcp_path)
    if not ov["exists"]:
        add("MCP 配置", "warn", "未找到 ~/.workbuddy/mcp.json（可选：金十 / Finnhub 不可用）",
            "参考 docs/tools-setup.md 配置；token / key 只放本机文件（权限 600）")
        return True
    if ov["error"]:
        add("MCP 配置", "warn", ov["error"], "检查 ~/.workbuddy/mcp.json 是否为合法 JSON")
        return True

    servers = ov["servers"]
    guide = "按 docs/tools-setup.md 写入 ~/.workbuddy/mcp.json → 完全退出重启 WorkBuddy → 连接器管理页点「信任」"

    j = servers.get("jin10")
    if j and j["has_auth"]:
        add("MCP 金十", "ok", "已配置（远程 HTTP，token 已设置）")
    else:
        add("MCP 金十", "warn", "未配置：本周日历 / 7x24 快讯不可用（主链路不受影响）", guide)

    f = servers.get("finnhub")
    if not f:
        add("MCP Finnhub", "warn", "未配置：分析师预期 / 内部人交易 / 财报 surprise 不可用", guide)
        return True
    if not f["has_auth"]:
        add("MCP Finnhub", "warn", "缺 FINNHUB_API_KEY",
            "finnhub.io 免费注册后，把 key 填进 mcp.json 的 finnhub.env.FINNHUB_API_KEY")
        return True
    cmd = f["command"]
    resolved = shutil.which(cmd) or (cmd if os.path.exists(os.path.expanduser(cmd)) else None)
    if not resolved:
        add("MCP Finnhub", "warn", f"找不到可执行文件：{cmd or '(空)'}", guide)
        return True
    entry = f["args"][0] if f["args"] else ""
    if entry and not os.path.exists(os.path.expanduser(entry)):
        add("MCP Finnhub", "warn", f"入口文件不存在：{entry}", guide)
        return True
    major = _node_major(resolved) if os.path.basename(resolved).lower().startswith("node") else None
    if major is not None and major < 24:
        add("MCP Finnhub", "warn", f"Node v{major} < 24，finnhub-mcp-server 起不来",
            "改用 Node ≥24 的绝对路径做 command（docs/tools-setup.md §五）")
        return True
    add("MCP Finnhub", "ok", "已配置（本地 stdio" + (f"，Node v{major}" if major else "") + "）")
    return True


# ---------------------------------------------------------------- 主流程

def main():
    ap = argparse.ArgumentParser(description="quant 环境自检")
    ap.add_argument("--quick", action="store_true", help="跳过网络请求")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    print("=" * 62)
    print("quant 环境自检")
    print("=" * 62)
    _env = os.environ.get("QUANT_SKILLS_ROOT", "").strip()
    print(f"项目根目录：{SKILLS_ROOT}" + (f"（来自 QUANT_SKILLS_ROOT={_env}）" if _env else ""))
    print()

    print("【1】运行环境")
    py_ok = check_python()
    dep_ok = check_deps()
    print()

    print("【2】数据源（Longbridge）")
    cli_ok = check_longbridge_cli()
    auth_ok = check_longbridge_auth() if cli_ok else False
    data_ok = check_data_access(args.quick) if (cli_ok and auth_ok) else False
    print()

    print("【3】项目完整性")
    skills_ok = check_skills()
    boot_ok = check_bootstrap() if skills_ok else False
    print()

    print("【4】配置文件")
    cfg_ok = check_configs()
    print()

    print("【5】MCP 补充源（可选）")
    check_mcp()
    print()

    fails = [r for r in results if r["status"] == "fail"]
    warns = [r for r in results if r["status"] == "warn"]

    print("=" * 62)
    if not fails:
        print(f"{OK} 环境就绪（{len(warns)} 项提示）")
        print()
        print("下一步：")
        print("  cd ../quant-workflow/tests && python3 test_all.py   # 自测全部断言")
        print("  cd ../quant-workflow/scripts && python3 run_daily.py --universe core")
    else:
        print(f"{FAIL} 有 {len(fails)} 项必须修复（{len(warns)} 项提示）")
        print()
        hints = fix_hint()
        if hints:
            print("需要处理的问题（去重后）：")
            for i, (name, fx) in enumerate(hints, 1):
                first = fx.strip().split("\n")[0]
                print(f"  {i}. [{name}] {first}")
                for extra in fx.strip().split("\n")[1:]:
                    print(f"     {extra}")
            print()
        print("修完重新运行：python3 doctor.py")
    print("=" * 62)

    if args.json:
        print(json.dumps({
            "ok": not fails,
            "fails": len(fails), "warns": len(warns),
            "results": results,
        }, ensure_ascii=False, indent=2))

    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
