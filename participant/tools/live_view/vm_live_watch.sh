#!/usr/bin/env bash
# Theo dõi lượt chạy đang diễn ra trên VM và gom ảnh/log mới nhất vào một thư mục cố định.
# Chỉ đọc output/ của evaluator, không đụng tới policy hay tiến trình mô phỏng.
#
# Cách dùng (trên VM, từ thư mục gốc repo, trong một cửa sổ tmux riêng):
#   bash participant/tools/live_view/vm_live_watch.sh            # mặc định 10 s/lần
#   INTERVAL=5 LIVE_DIR=$HOME/phyrc_live bash participant/tools/live_view/vm_live_watch.sh
#
# Kết quả trong $LIVE_DIR (mặc định ~/phyrc_live):
#   latest_rgb.png, latest_depth.png, latest_depth_valid.png  ảnh mới nhất (ghi đè mỗi lần)
#   history/<stamp>_rgb.png                                    giữ KEEP ảnh RGB gần nhất
#   status.md                                                  tóm tắt log: phase, mốc S3_*, lỗi
set -u
REPO_DIR=${REPO_DIR:-$PWD}
OUT_DIR=${OUT_DIR:-$REPO_DIR/output}
LIVE_DIR=${LIVE_DIR:-$HOME/phyrc_live}
INTERVAL=${INTERVAL:-10}
KEEP=${KEEP:-40}
ONCE=${ONCE:-0}

mkdir -p "$LIVE_DIR/history"
echo "[live] doc $OUT_DIR -> $LIVE_DIR moi ${INTERVAL}s (Ctrl+C de dung)"

newest() { ls -1t "$@" 2>/dev/null | head -n 1; }

copy_atomic() {  # chép qua file tạm rồi mv để bên kéo về không đọc phải ảnh đang ghi dở
  local src=$1 dst=$2
  [ -f "$src" ] || return 0
  cp -f "$src" "$dst.tmp" 2>/dev/null && mv -f "$dst.tmp" "$dst"
}

last_rgb=""
while :; do
  log=$(newest "$OUT_DIR"/*.log)
  lan=$(newest -d "$OUT_DIR"/anh/lan_*/)
  lan=${lan%/}
  rgb=""
  [ -n "$lan" ] && rgb=$(newest "$lan"/*_rgb.png)

  if [ -n "$rgb" ] && [ "$rgb" != "$last_rgb" ]; then
    stem=${rgb%_rgb.png}
    copy_atomic "$rgb" "$LIVE_DIR/latest_rgb.png"
    copy_atomic "${stem}_depth.png" "$LIVE_DIR/latest_depth.png"
    copy_atomic "${stem}_depth_valid.png" "$LIVE_DIR/latest_depth_valid.png"
    cp -f "$rgb" "$LIVE_DIR/history/$(basename "$lan")_$(basename "$rgb")" 2>/dev/null
    ls -1t "$LIVE_DIR"/history/*_rgb.png 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -f
    last_rgb=$rgb
  fi

  {
    echo "# Trạng thái lượt chạy (cập nhật $(date '+%Y-%m-%d %H:%M:%S %Z'))"
    echo
    echo "- Log: \`${log:-chưa có}\`"
    echo "- Thư mục ảnh: \`${lan:-chưa có}\`"
    echo "- Ảnh mới nhất: \`$(basename "${rgb:-chưa có}")\`"
    if [ -n "$lan" ]; then
      echo "- Số ảnh RGB đã lưu: $(ls -1 "$lan"/*_rgb.png 2>/dev/null | wc -l)"
    fi
    if [ -n "$log" ]; then
      t=$(grep -a '^\[RGBD\] {' "$log" | tail -n 1 | grep -ao '"t": *[0-9.]*' | head -n 1 | grep -ao '[0-9.]*$')
      echo "- Thời gian mô phỏng gần nhất (trường t của [RGBD]): ${t:-?} s"
      echo "- Tiến trình còn chạy: $(pgrep -f evaluate_policy.py >/dev/null && echo có || echo không)"
      echo
      echo "## Mốc quan trọng (25 dòng cuối)"
      echo '```'
      grep -aE '^\[(STEP3|POLICY|SNAPSHOT|STEP1_DONE)\]|BOTH_|S3_[A-Z_]+|FINAL SCORE|EXCEPTION|Traceback|Error' "$log" \
        | grep -av '^\[RGBD\] {' | tail -n 25 | cut -c1-300
      echo '```'
      echo
      echo "## 5 dòng cuối của log"
      echo '```'
      tail -n 5 "$log" | cut -c1-300
      echo '```'
    fi
  } > "$LIVE_DIR/status.md.tmp" && mv -f "$LIVE_DIR/status.md.tmp" "$LIVE_DIR/status.md"

  [ "$ONCE" = 1 ] && break
  sleep "$INTERVAL"
done
