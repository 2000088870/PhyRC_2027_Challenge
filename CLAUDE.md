@AGENTS.md

# Ghi chú nhanh cho Claude Code

- **Ngôn ngữ:** mọi giải thích, đề xuất và báo cáo viết bằng tiếng Việt; giữ nguyên thuật ngữ kỹ thuật, tên hàm, đường dẫn và lệnh.
- **File lõi của BTC, không được sửa:** `src/PhyRC_Sim/`, `config/`, `docs/competition/`. Hook `.claude/hooks/guard.py` chặn Edit/Write và lệnh shell ghi vào các thư mục này (RULES.md mục 5, AGENTS.md Điều 14.2). Muốn thử biến thể để nghiên cứu thì sao chép ra ngoài và gắn nhãn `RESEARCH_ONLY`.
- **Lệnh Git bị hook chặn:** `git push --force`/`-f`/`--force-with-lease`, `git reset --hard`, `git add .`/`-A`/`--all` (AGENTS.md Điều 11).
- **Tài liệu theo dõi:** `README.md` là báo cáo tiến độ; `README_NHAT_KY.md` là nhật ký hoạt động (mục mới nhất ở trên cùng). `participant/journal/grasp-development.md` là nhật ký kỹ thuật cũ của phần gắp áo, giữ làm tài liệu tham khảo.
- **Kiểm toán tính hợp lệ:** subagent `rules-auditor` (`.claude/agents/rules-auditor.md`) chỉ đọc và đối chiếu policy, script hoặc diff với RULES.md theo 7 mục. Bắt buộc gọi trước mỗi lượt chấm điểm dùng làm kết quả (AGENTS.md Điều 14.3).
- **Ghi nhật ký:** người dùng gọi `/nhat-ky <tên công việc>` để chèn một mục đúng mẫu Điều 8.2 vào `README_NHAT_KY.md`, có điền sẵn thời gian, branch và commit. Skill không tự commit.
- **Code của nhóm:** `participant/step3_v16/` (5 file chạy policy Step 3 v16, điểm vào `new_policy_closed_loop.py` với hàm `load_policy`). Kết quả test offline v16 chỉ có log ở `participant/journal/v16-offline-tests.txt`; mã test chưa có trong repo.
- **Chạy policy v16 trên VM** (cần Isaac Sim và GPU, không chạy được trong container cloud):

  ```bash
  STRETCH4_STEP3_MODE=roll-first-r0 ./run.sh python /scripts/evaluate_policy.py \
    --policy /project/participant/step3_v16/new_policy_closed_loop.py \
    --profile actor_rgbd --seeds 0 --seconds 300 \
    --output /output/step3_v16_seed0
  ```

- **Kiểm tra hook:** sau khi sửa `.claude/hooks/guard.py`, chạy `python3 .claude/hooks/test_guard.py` (27 ca chặn/cho phép, không cần Isaac Sim).

## Bắt đầu phiên Claude Code trên VM (VS Code Remote-SSH)

Khi được mở trên VM, trước khi làm việc gì:

0. Nếu có file trong `participant/handoff/` chưa có kết quả trong `README_NHAT_KY.md`, đó là việc được giao cho phiên này; đọc và làm theo file đó.
1. Đọc mục **"Đang làm"** ở đầu `README.md` và 3 mục mới nhất của `README_NHAT_KY.md` để biết việc hiện tại, trạng thái và bước tiếp theo. Không đoán tiến độ từ tên file hay file rời trong thư mục.
2. Chạy `git status --short --branch` và `git log -3 --oneline`. Nếu branch đang đứng sau `origin/main`, báo người dùng trước khi pull. Thư mục repo trên VM có nhiều file rời ngoài Git (bản sao policy cũ, zip log, `WORK_*.md`, thư mục `research/`); coi chúng là tài liệu tham khảo cũ, không phải trạng thái hiện tại.
3. Khi đối chiếu bản đang chạy với repo (AGENTS.md Điều 2), so `sha256sum` của 5 file runtime với `participant/step3_v16/`. Ở các lượt trước, 5 file được chép phẳng cạnh `run.sh` và chạy bằng `--policy /project/new_policy_closed_loop.py`, nên bản ở gốc repo có thể khác bản trong `participant/step3_v16/`.

Thông tin môi trường VM (ghi ngày 2026-12-02):

- Repo: `/home/nguyenchianh7777/PhyRC_2027_Challenge`; người dùng đăng nhập SSH bằng tài khoản khác (`$HOME` riêng), nên lệnh `run.sh` chạy qua `sudo env GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0="$PWD" ...`. Lệnh đầy đủ trong tmux nằm ở `README.md`, mục chạy v16.
- Output: log `output/<run>.log` (tee), kết quả evaluator `output/<run>/`, ảnh và `servo_trace.jsonl` ở `output/anh/lan_MMDD_HHMMSS/`.
- Xem ảnh trong lúc chạy: đọc `participant/tools/live_view/README.md`. Policy quyết định khi nào chụp (bản `participant/step3_v16_snapchg/` chụp thêm khi ảnh camera thay đổi); `vm_live_watch.sh` quét mỗi 1 s, chép mọi ảnh mới vào `~/phyrc_live/` (`latest.png`, `history/`, `new_images.txt`, `status.md`). Claude trên VM đọc các file này bằng Read.
- Mỗi lượt chạy hoặc sửa policy: ghi `README_NHAT_KY.md` (dùng `/nhat-ky`), cập nhật mục "Đang làm" trong `README.md` nếu trạng thái đổi, commit lên branch riêng và mở PR, không push thẳng `main`.
