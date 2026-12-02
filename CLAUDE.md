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
