#!/usr/bin/env bash
# Theo dõi lượt chạy đang diễn ra trên VM và gom ảnh/log mới nhất vào một thư mục cố định.
# Chỉ đọc output/ của evaluator, không đụng tới policy hay tiến trình mô phỏng.
#
# Cách dùng (trên VM, từ thư mục gốc repo, trong một cửa sổ tmux riêng):
#   bash participant/tools/live_view/vm_live_watch.sh            # mặc định quét 1 s/lần
#   INTERVAL=5 LIVE_DIR=$HOME/phyrc_live bash participant/tools/live_view/vm_live_watch.sh
#
# Kết quả trong $LIVE_DIR (mặc định ~/phyrc_live):
#   latest.png                    ảnh RGB (dải 5 camera) mới nhất policy vừa lưu, bất kể lý do chụp
#   latest_depth.png              ảnh depth mới nhất (chỉ có ở các mốc policy lưu cả depth)
#   history/<lan>_<tên gốc>.png   MỌI ảnh RGB mới theo đúng thứ tự, không bỏ ảnh nào; giữ KEEP ảnh gần nhất
#   new_images.txt                danh sách ảnh mới chép ở lần quét gần nhất
#   status.md                                                  tóm tắt log: phase, mốc S3_*, lỗi
set -u
REPO_DIR=${REPO_DIR:-$PWD}
OUT_DIR=${OUT_DIR:-$REPO_DIR/output}
LIVE_DIR=${LIVE_DIR:-$HOME/phyrc_live}
INTERVAL=${INTERVAL:-1}
KEEP=${KEEP:-400}
ONCE=${ONCE:-0}

mkdir -p "$LIVE_DIR/history"
echo "[live] doc $OUT_DIR -> $LIVE_DIR moi ${INTERVAL}s (Ctrl+C de dung)"

newest() { ls -1t "$@" 2>/dev/null | head -n 1; }

copy_atomic() {  # chép qua file tạm rồi mv để bên kéo về không đọc phải ảnh đang ghi dở
  local src=$1 dst=$2
  [ -f "$src" ] || return 0
  cp -f "$src" "$dst.tmp" 2>/dev/null && mv -f "$dst.tmp" "$dst"
}

seen="$LIVE_DIR/.seen"; touch "$seen"
rgb=""
while :; do
  log=$(newest "$OUT_DIR"/*.log)
  lan=$(newest -d "$OUT_DIR"/anh/lan_*/)
  lan=${lan%/}
  : > "$LIVE_DIR/new_images.txt"
  if [ -n "$lan" ]; then
    # Mọi PNG chưa thấy, cũ trước mới sau. Ảnh RGB là mọi PNG không có đuôi _depth/_depth_valid.
    while IFS= read -r f; do
      name=$(basename "$f")
      grep -qxF "$lan/$name" "$seen" && continue
      echo "$lan/$name" >> "$seen"
      case "$name" in
        *_depth_valid.png) continue ;;
        *_depth.png) copy_atomic "$f" "$LIVE_DIR/latest_depth.png" ;;
        *) cp -f "$f" "$LIVE_DIR/history/$(basename "$lan")_$name" 2>/dev/null
           copy_atomic "$f" "$LIVE_DIR/latest.png"; rgb=$f
           echo "$name" >> "$LIVE_DIR/new_images.txt" ;;
      esac
    done < <(ls -1tr "$lan"/*.png 2>/dev/null)
    ls -1t "$LIVE_DIR"/history/*.png 2>/dev/null | tail -n +$((KEEP + 1)) | xargs -r rm -f
  fi

  {
    echo "# Trạng thái lượt chạy (cập nhật $(date '+%Y-%m-%d %H:%M:%S %Z'))"
    echo
    echo "- Log: \`${log:-chưa có}\`"
    echo "- Thư mục ảnh: \`${lan:-chưa có}\`"
    echo "- Ảnh mới nhất: \`$(basename "${rgb:-chưa có}")\`"
    if [ -n "$lan" ]; then
      echo "- Số ảnh đã lưu trong lượt: $(ls -1 "$lan"/*.png 2>/dev/null | grep -vc '_depth')"
      echo "- Ảnh mới ở lần quét này: $(wc -l < "$LIVE_DIR/new_images.txt")"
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
