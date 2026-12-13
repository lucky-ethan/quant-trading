#!/usr/bin/env bash
# quant 同步脚本：仓库 ↔ 运行副本
#
# 用法：
#   ./sync.sh status     # 查看两边差异（默认）
#   ./sync.sh to-repo    # 运行副本 → 仓库（改完代码后同步，再 commit）
#   ./sync.sh to-skills  # 仓库 → 运行副本（git pull 后同步）
#
# 设计：
#   - 只同步「代码 + 文档 + 配置」，个人数据永不覆盖
#   - 用 rsync dry-run 统计差异（diff 不支持 exclude，会把 output/ 误报成差异）

set -uo pipefail

REPO="/Users/chukun/work/workspace/ai-work/quant-trading"
SKILLS="$HOME/.workbuddy/skills"
DIRS=(quant-core quant-signals quant-portfolio quant-research quant-workflow quant-history)

# 永不同步（个人数据 / 构建产物）
EXCLUDES=(
  --exclude=output/
  --exclude=__pycache__/
  --exclude=*.pyc
  --exclude=positions.json
  --exclude=*.jsonl
  --exclude=*.log
  --exclude=.DS_Store
)

do_status() {
  echo "仓库: $REPO"
  echo "副本: $SKILLS"
  echo
  local total=0
  for d in "${DIRS[@]}"; do
    if [ ! -d "$SKILLS/$d" ]; then
      echo "  ⚠️  缺少副本: $d"
      continue
    fi
    # -c 校验和比对；第3位 s=大小变化 ===需校验 → 均为内容差异
    # 只认 >f（需传输的文件），忽略 >d 目录与仅时间戳变化
    local out n
    out=$(rsync -anc --delete --itemize-changes "${EXCLUDES[@]}" \
            "$REPO/$d/" "$SKILLS/$d/" 2>/dev/null | grep -E '^>f.[s=]' || true)
    n=$(printf '%s' "$out" | grep -c . || true)
    total=$((total + n))
    if [ "$n" -eq 0 ]; then
      echo "  ✅ $d 一致"
    else
      echo "  ⚠️  $d 内容差异 $n 处"
      printf '%s\n' "$out" | head -5 | sed 's/^/       /'
    fi
  done
  echo
  if [ "$total" -eq 0 ]; then
    echo "两边内容完全一致（不含 output/ 与个人数据）"
  else
    echo "合计 $total 处内容差异"
  fi
}

do_sync() {
  local from="$1" to="$2" label="$3"
  echo "同步方向：$label"
  echo
  for d in "${DIRS[@]}"; do
    if [ ! -d "$from/$d" ]; then
      echo "  跳过 $d（源不存在）"
      continue
    fi
    mkdir -p "$to/$d"
    rsync -a --delete "${EXCLUDES[@]}" "$from/$d/" "$to/$d/"
    echo "  ✅ $d"
  done
  echo
  echo "完成。"
}

cmd="${1:-status}"
case "$cmd" in
  status)    do_status ;;
  to-repo)
    do_sync "$SKILLS" "$REPO" "运行副本 → 仓库"
    echo
    echo "下一步："
    echo "  cd $REPO && git add -A && git commit -m '...' && git push"
    ;;
  to-skills)
    do_sync "$REPO" "$SKILLS" "仓库 → 运行副本"
    echo
    echo "下一步："
    echo "  cd $SKILLS/quant-workflow/tests && python3 test_all.py"
    ;;
  *)  echo "用法: $0 {status|to-repo|to-skills}"; exit 1 ;;
esac
