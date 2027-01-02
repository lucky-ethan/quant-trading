#!/usr/bin/env bash
# 本地 / CI 统一自检入口（2026-12-30，第 4 批）
#   bash scripts/ci.sh
# 干四件事：编译 → quant-workflow 测试 → quant-history 测试 → 校验全部示例报告
# 依赖：Python ≥3.10、pandas、numpy（仅此；不联网、不需要 Longbridge / MCP key）
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== [1/4] 编译全部脚本 =="
python3 -m compileall -q quant-core/scripts quant-signals/scripts quant-portfolio/scripts \
  quant-research/scripts quant-workflow/scripts quant-history/scripts quant-history/tests

echo "== [2/4] quant-workflow 测试 =="
(cd quant-workflow/tests && python3 test_all.py) | tail -3

echo "== [3/4] quant-history 测试 =="
(cd quant-history/tests && python3 test_all.py) | tail -3

echo "== [4/4] 校验示例报告 =="
python3 quant-workflow/scripts/validate_report.py examples/ant-report-20261220.md | head -1
python3 quant-workflow/scripts/validate_report.py examples/nvda-report-20261213.md | head -1
python3 quant-workflow/scripts/validate_report.py examples/nvda-thesis-20261229.md --profile thesis | head -1

echo "== [5/6] market_day 交易日自检 =="
python3 -c "import sys; sys.path.insert(0,'quant-workflow/scripts'); import market_day as m; from datetime import date; assert not m.is_trading_day(date(2027,1,1))[0]; assert m.is_trading_day(date(2027,1,4))[0]; print('  节假日/周末判休市、交易日判开盘 ok')"

echo "== [6/6] macro_fed / liquidity_auto 离线自检 =="
python3 quant-core/scripts/macro_fed.py --offline --json | python3 -c "import json,sys; d=json.load(sys.stdin); assert d['fed']['stance'] in ('HAWKISH','DOVISH','NEUTRAL','UNKNOWN'); print('macro_fed offline ok:', d['fed']['stance'], d['rates_mult'])"
python3 -c "import sys; sys.path.insert(0,'quant-core/scripts'); import liquidity_auto as la; assert la._chg_pct([('a',100.0),('b',90.0)],1)==-10.0; print('liquidity_auto 离线 ok')"

echo "== [7/7] lookahead 前视门禁自检（离线） =="
python3 quant-research/scripts/lookahead_check.py | head -3

echo "== CI 全部通过 =="
