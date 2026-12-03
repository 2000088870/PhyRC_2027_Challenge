# Bàn giao cho Claude Code trên VM · Việc 1a: chạy thử v16 một lần và theo dõi ảnh output gần realtime

Ngày giao: 2026-12-02. Người giao: pannacotta (qua phiên Claude trên claude.ai). Người nhận: Claude Code trong VS Code Remote-SSH, host `gcp-newmain`.

Xưng hô và ngôn ngữ: viết tiếng Việt, giữ thuật ngữ tiếng Anh; Claude xưng "tôi", gọi người dùng là "pannacotta" (không gọi "Anh").

## Bối cảnh

- Mục tiêu lớn của Việc 1: hai robot gắp, nâng áo lên không trung và giữ trên 5 s. Điểm xuất phát là Step 3 v16 (`participant/step3_v16/`): R0 roll tới −45° trên cao rồi hạ đầu ngàm tới độ cao mép áo, R1 giữ. V16 **chưa có** pha nâng và giữ.
- Việc 1a (file này) chỉ là: chạy v16 seed 0 một lần trên VM với bản **`participant/step3_v16_snapchg/`** (điều khiển giống v16, thêm chụp ảnh khi ảnh camera thay đổi), kiểm tra cách xem ảnh realtime (phương án **(a)**: Claude trên VM tự đọc `~/phyrc_live/`), và ghi kết quả vào repo. Không sửa policy trong việc này. Quy trình xem ảnh và điều kiện chụp: `participant/tools/live_view/README.md`.
- **Trạng thái 2026-12-03 (cập nhật sau lượt chạy đầu):** pannacotta đã chốt bản `step3_v16_snapchg` và đã merge vào `main` (PR #5 và #6). Việc 1a đã chạy **một phần**: lượt `step3_v16_snapchg_seed0_300s_20261203_044429` chạy tới t ≈ 88 s mô phỏng rồi dừng thủ công, không có điểm. Kết quả, số đo và ảnh xem ở `README_NHAT_KY.md` (mục 2026-12-03 05:30 UTC). Mục đích lượt đó chỉ là kiểm tra khâu chụp ảnh realtime, chưa sửa bước gắp áo. **Chạy lại hay chạy thêm seed chỉ khi pannacotta bảo.** Cách chạy đã kiểm chứng nằm ở mục "Cập nhật 2026-12-03" ngay dưới.
- pannacotta đã xác nhận ngày 2026-12-02: 5 file runtime ở gốc repo trên VM là bản v16 (khớp `participant/step3_v16/`). Ngày 2026-12-03 đã đối chiếu sha256: 5 file đó giống từng byte `participant/step3_v16/`; bốn file con của `step3_v16_snapchg` giống byte v16, chỉ `new_policy_closed_loop.py` khác.

## Cập nhật 2026-12-03: cách chạy đã kiểm chứng trên VM

Thư mục dùng chung `/home/nguyenchianh7777/PhyRC_2027_Challenge` thuộc thành viên khác: `origin` ở đó là repo `nguyenchianh7777-svg/phyrc2027-team-private` và có nhiều file rời; việc remote không khớp là bình thường. Remote chính của pannacotta là `panna` (`github.com/2000088870/PhyRC_2027_Challenge`). Claude chạy bằng user `leanh8102007pc`, không có quyền Docker nên pannacotta tự dán lệnh chạy vào terminal root; Claude chỉ theo dõi và ghi nhật ký.

**Môi trường làm việc (đã tạo, nằm ngoài Git):** worktree `/home/leanh8102007pc/PhyRC_panna` tạo bằng `git worktree add --no-track -b <nhánh> /home/leanh8102007pc/PhyRC_panna panna/main`. Trong đó `cache`, `output`, `.runtime`, `.venv`, `assets/downloads` là symlink tới thư mục dùng chung, nên `run.sh` thấy đủ dữ liệu và kết quả vẫn ghi vào `output/` chung. Các symlink này đã có trong `.gitignore`. Mở Claude Code từ thư mục worktree để `CLAUDE.md` và hook trong `.claude/` có hiệu lực. `run.sh` và `sitecustomize.py` của thư mục dùng chung có thêm chế độ WebRTC (`gui --stream`) mà `main` chưa có; lệnh `evaluate_policy.py` không dùng chế độ đó.

**Lệnh pannacotta dán vào terminal root (đã chạy được, từng khối một):**

```bash
tmux kill-session -t step3_v16      # chỉ khi phiên cũ còn
cd /home/leanh8102007pc/PhyRC_panna
run="step3_v16_snapchg_seed0_300s_$(date +%Y%m%d_%H%M%S)"
echo "$run" > /home/leanh8102007pc/phyrc_current_run.txt
tmux new-session -d -s step3_v16 -n run "cd $PWD && set -o pipefail && env GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$PWD STRETCH4_STEP3_MODE=roll-first-r0 ./run.sh python /scripts/evaluate_policy.py --policy /project/participant/step3_v16_snapchg/new_policy_closed_loop.py --profile actor_rgbd --seeds 0 --seconds 300 --output /output/$run 2>&1 | tee output/$run.log; echo RUN_EXIT=\$? >> output/$run.log; exec bash"
# chờ 2–3 phút cho tới khi policy tạo thư mục ảnh của lượt mới, rồi:
tmux new-window -t step3_v16 -n live "cd /home/leanh8102007pc/PhyRC_panna && sudo -u leanh8102007pc -H env LIVE_DIR=/home/leanh8102007pc/phyrc_live bash participant/tools/live_view/vm_live_watch.sh"
```

Chạy watcher bằng user `leanh8102007pc` với `LIVE_DIR=/home/leanh8102007pc/phyrc_live` để Claude đọc được ảnh (chạy bằng root thì mặc định ghi vào `/root/phyrc_live`, Claude không đọc được).

**Điều cần biết (từ lượt 2026-12-03):**

- **Thời gian:** khoảng 28 s thực cho mỗi giây mô phỏng; chạy đủ 300 s mô phỏng mất khoảng 2 giờ 20 phút. Ghi chú "5–15 phút" trong `participant/tools/live_view/README.md` không đúng với lượt này (chưa sửa).
- **Không bấm `Ctrl+C` trong cửa sổ `run`:** nó chỉ dừng phần `tee` (log ghi `RUN_EXIT=130`), còn container Docker vẫn chạy ngầm. Muốn rời cửa sổ thì dùng `Ctrl+B` rồi `D`. Muốn dừng thật: `docker stop <tên container>` (xem tên bằng `docker ps`), rồi `tmux kill-session -t step3_v16`. Dừng mô phỏng chỉ làm khi pannacotta cho phép.
- **Docker có thể báo `unhealthy`** trong lúc log và ảnh vẫn tiến đều; nguyên nhân chưa biết, chưa thấy ảnh hưởng.
- **Hai lỗi của watcher (chưa sửa):** (1) nó lấy thư mục `lan_*` mới nhất, nên trước khi lượt mới tạo thư mục ảnh thì nó chép ảnh của lượt cũ vào `history/`; (2) `status.md` ghi thời gian mô phỏng là `?` vì watcher tìm trường `"t"` trong khi log `[RGBD]` dùng `"time"`. Chỉ đọc ảnh có `t` và giờ sau khi lượt bắt đầu.
- **Ngưỡng chụp theo ảnh đổi quá nhạy ở pha `NAV`:** gần 4 ảnh/s mô phỏng, cả 5 camera cùng "đổi". Chưa chỉnh `IMAGE_CHANGE_*`.
- **Điểm dừng của lượt 044429:** phase `S3_VERIFY` với `waiting_robots=[1]` từ t ≈ 73 s đến 89 s, không chuyển phase; chưa biết vì sao R1 chưa sẵn sàng.

**Việc còn mở:** sửa watcher (lọc theo lượt hiện tại, đọc `"time"`), chỉnh ngưỡng chụp, sửa ghi chú thời gian trong `participant/tools/live_view/README.md`, và quyết định có chạy lại cho đủ 300 s hay không. Chưa sửa bước gắp áo.

## Các bước (kế hoạch ban đầu ngày 2026-12-02)

Các bước dưới đây là kế hoạch bàn giao ban đầu. Lệnh và đường dẫn thực tế đã dùng nằm ở mục "Cập nhật 2026-12-03" ở trên; nếu khác nhau thì theo mục đó.

### 0. Kiểm tra repo (AGENTS.md Điều 2, Điều 11.1)

```bash
cd /home/nguyenchianh7777/PhyRC_2027_Challenge
git status --short --branch
git remote -v
git log -3 --oneline
```

- Remote chính phải là `panna` = `github.com/2000088870/PhyRC_2027_Challenge`. Nếu `panna` không có hoặc trỏ chỗ khác, dừng và báo pannacotta. Việc `origin` của thư mục dùng chung trỏ sang repo khác là bình thường (xem mục "Cập nhật 2026-12-03").
- Nếu branch đứng sau `origin/main` và không có thay đổi đã track bị sửa, chạy `git pull --ff-only`. Nhiều file rời chưa track (`WORK_*.md`, `policy*.py`, zip, `research/`) là bình thường, không xóa, không `git add`.
- Xác nhận có `participant/tools/live_view/vm_live_watch.sh` và file bàn giao này sau khi pull.
- Đối chiếu hash (ghi kết quả vào nhật ký):

```bash
sha256sum participant/step3_v16/* participant/step3_v16_snapchg/* | sort -k2
for f in new_policy_closed_loop.py rgbd_servo.py robot_depth.py static_robot_camera.json step3_shell.py; do sha256sum "$f"; done
```

Hash v16 trong repo: `new_policy_closed_loop.py 73b52ea5…e1ff`, `rgbd_servo.py b1db39d6…06e`, `robot_depth.py 824f40c9…782`, `static_robot_camera.json 6ec600f5…4bb`, `step3_shell.py 91c05dbd…934b`.

### 1. Khởi chạy trong tmux (một lượt, seed 0, 300 s mô phỏng)

Ngân sách: **đúng 1 lượt**. Không tự chạy lại hay thêm seed nếu chưa hỏi pannacotta (AGENTS.md Điều 5). Lượt này là **chẩn đoán**, không dùng làm điểm chính thức, nên không bắt buộc `rules-auditor`; nếu sau này muốn báo điểm như kết quả thì phải chạy `rules-auditor` trước (Điều 14.3).

Kiểm tra trước: `sudo -n true` (nếu lỗi vì cần mật khẩu, nhờ pannacotta tự dán lệnh vào tmux), `nvidia-smi` (GPU rảnh), `tmux ls` (không có lượt khác đang chạy). Rồi:

```bash
cd /home/nguyenchianh7777/PhyRC_2027_Challenge
mkdir -p output
run="step3_v16_seed0_300s_$(date +%Y%m%d_%H%M%S)"
echo "$run" > ~/phyrc_current_run.txt
tmux new-session -d -s step3_v16 -n run \
  "cd $PWD && set -o pipefail && sudo env GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$PWD STRETCH4_STEP3_MODE=roll-first-r0 ./run.sh python /scripts/evaluate_policy.py --policy /project/participant/step3_v16_snapchg/new_policy_closed_loop.py --profile actor_rgbd --seeds 0 --seconds 300 --output /output/$run 2>&1 | tee output/$run.log; echo RUN_EXIT=\$? >> output/$run.log; exec bash"
tmux new-window -t step3_v16 -n live "cd $PWD && bash participant/tools/live_view/vm_live_watch.sh"
```

Dùng `participant/step3_v16_snapchg/...` (bản trong Git) để lượt chạy gắn được với commit. Bốn file con giống byte với `participant/step3_v16/`; chỉ `new_policy_closed_loop.py` khác ở phần chụp ảnh. pannacotta có thể xem bằng `tmux attach -t step3_v16` (đổi cửa sổ `Ctrl+B` rồi `0`/`1`).

Trong 2 phút đầu, xác nhận log có dòng `[STEP3] step3-r0-roll-first-v16 mode=roll-first-r0` và `[SNAPSHOT] image-change-v1 ...`. Nếu thấy mode khác hoặc lỗi import, dừng lượt (`tmux kill-session -t step3_v16`) và báo.

### 2. Theo dõi ảnh gần realtime (phương án a)

Lặp khoảng mỗi 60 s thời gian thực cho tới khi log có `FINAL SCORE` hoặc `RUN_EXIT=`:

1. Đọc `~/phyrc_live/status.md` (thời gian mô phỏng, phase, mốc `S3_*`, lỗi) và `new_images.txt`.
2. Đọc ảnh `~/phyrc_live/latest.png` bằng Read. Khi có mốc mới, mở thêm các ảnh quanh mốc đó trong `~/phyrc_live/history/` và `latest_depth.png`.
3. Ghi một dòng vào `output/<run>_notes.md`: giờ thực, `t` mô phỏng, phase/mốc, điều nhìn thấy trên ảnh (vị trí hai ngàm so với mép áo, áo có bị kéo/xê dịch, R1 có giữ không).

Mốc cần chú ý theo thứ tự: `BOTH_READY`/Step1, `ALIGNED` (Step2 bàn giao), `S3_ROLL_COMPLETE` (roll ≈ −45°), `S3_TIP_HEIGHT_REACHED` (sai số độ cao ±0,7 mm), sau đó giữ tư thế. Ghi rõ nếu dừng ở mốc nào và `stop_reason`.

Đánh giá luôn công cụ xem ảnh: độ trễ từ lúc policy lưu PNG tới lúc có trong `~/phyrc_live` (so `t` trong tên ảnh với `t` trong `status.md`), ảnh có bị đọc dở không, có bỏ sót mốc không, và số ảnh `IMAGE_CHANGED_*` mỗi giây mô phỏng ở từng pha (nhiều quá hay thiếu so với chuyển động thấy được) để chỉnh ngưỡng `IMAGE_CHANGE_*`. Ghi thời gian thực của cả lượt để so với các lượt v16 trước.

### 3. Sau khi chạy xong

- Ghi `README_NHAT_KY.md` theo mẫu Điều 8.2 (dùng `/nhat-ky`): lệnh, commit, hash 5 file, seed, profile, thư mục output, trạng thái kết thúc, `FINAL SCORE` nếu có (ghi rõ là lượt chẩn đoán), mốc đạt được với `t`, nhận xét ảnh, đánh giá công cụ live view.
- Cập nhật mục "Đang làm" trong `README.md`: dòng "Chạy v16 seed 0 trên VM" và "Xem ảnh/log gần realtime".
- Không commit `output/`, PNG, log (đã có trong `.gitignore`). Có thể chép 2–3 ảnh mốc tiêu biểu (đã thu nhỏ) vào `participant/media/` nếu cần minh họa.
- Commit lên branch mới `vm/viec1a-chay-v16-<YYYYMMDD>`, push, mở PR vào `main`. Không push thẳng `main`, không force push.
- Báo pannacotta: đã chạy gì, kết thúc ra sao, mốc đạt được, link PR, việc còn mở. Đề xuất bước tiếp theo cho pha nâng/giữ 5 s dựa trên những gì thấy, nhưng chưa sửa code.

## Dấu hiệu nghiệm thu

- Có 1 lượt v16 seed 0 hoàn tất hoặc dừng có lý do, với log và thư mục ảnh xác định.
- `output/<run>_notes.md` có ít nhất các mốc đã đạt kèm nhận xét ảnh đọc trong lúc chạy.
- `README_NHAT_KY.md` và `README.md` được cập nhật, đã push và có PR.
