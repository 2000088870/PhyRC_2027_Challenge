# Nhật ký hoạt động PhyRC 2027

Tệp này là nhật ký hoạt động theo thời gian theo Điều 8.2 của `AGENTS.md`: mỗi lần sửa file, chạy thử nghiệm, đổi cấu hình, commit hoặc push đều được ghi lại tại đây. Mục mới nhất nằm trên cùng.

Phân biệt với các tài liệu khác:

- `README.md`: báo cáo tiến độ tổng quan của bài toán (Điều 8.1).
- `participant/journal/grasp-development.md`: nhật ký kỹ thuật chi tiết của phần gắp áo từ Step 1 đến Step 3 v16, viết trước khi có tệp này. Giữ nguyên làm tài liệu tham khảo; các hoạt động mới ghi tại đây và dẫn link sang đó khi cần.
- Các run có dùng thông tin bị RULES.md cấm cho mục đích nghiên cứu phải ghi nhãn `RESEARCH_ONLY` trong mục nhật ký (Điều 14).

---

## 2026-12-02 22:25 — Kiểm toán RULES.md cho 5 file step3_v16

- **Mục tiêu:** Theo yêu cầu người dùng, kiểm tra 5 file trong `participant/step3_v16/` có vi phạm `docs/competition/RULES.md` không (AGENTS.md Điều 14.3).
- **Phạm vi:** `participant/step3_v16/` (5 file) tại `main` `9ed19cf`; chỉ đọc, không sửa code.
- **Thay đổi:** Thêm báo cáo `participant/journal/audit-step3-v16-2026-12-02.md`.
- **Lệnh/thử nghiệm:** Chạy subagent `rules-auditor`; kiểm chứng lại thủ công bằng `grep` danh sách key `obs`, import, mặc định `STRETCH4_STEP3_MODE`, `SNAP` và `sha256sum`. Không chạy mô phỏng.
- **Kết quả:** Không phát hiện vi phạm; 7/7 mục ĐẠT (mục 3 còn phần cần xác minh về nguồn hằng số tinh chỉnh tay). 3 điểm mở trước khi nộp BTC: mode mặc định `diagnostic` tắt Step 3; `SNAP=True` ghi file chẩn đoán; thiếu clip action cuối ở nhánh Step 3. Hash 5 file ghi trong báo cáo.
- **Kiểm tra:** Kiểm tra tĩnh. Chưa xác nhận bản trên VM; chưa so hình học JSON với USD.
- **Git:** Branch `claude/project-thread-f3x7lr` tạo lại từ `main` tại `9ed19cf`. Commit, push và PR: xem lịch sử Git và PR tương ứng.
- **Ghi chú/việc tiếp theo:** Nếu người dùng đồng ý, sửa 3 điểm mở trong một bản mới (không sửa đè v16) rồi chạy lại `rules-auditor`.

## 2026-12-02 21:55 — Thêm subagent rules-auditor và skill /nhat-ky

- **Mục tiêu:** Hoàn tất bước 2 của đề xuất thiết lập Claude Code mà người dùng đã đồng ý: có công cụ kiểm tra tính hợp lệ theo RULES.md trước khi chấm điểm (Điều 14.3) và công cụ ghi nhật ký đúng mẫu (Điều 8.2).
- **Phạm vi:** `.claude/agents/`, `.claude/skills/`, `CLAUDE.md`, `README_NHAT_KY.md`. Không đụng code policy, evaluator hay cấu hình.
- **Thay đổi:**
  - `.claude/agents/rules-auditor.md` (mới): subagent chỉ đọc (Read, Grep, Glob, Bash cho lệnh đọc). Đọc lại RULES.md, `config/policy_interface.json`, POLICY.md, DATA.md, AGENTS.md Điều 3 và 14; lần theo `load_policy`, import, file được mở và biến môi trường; kiểm 7 mục (đầu vào đặc quyền, nguồn gián tiếp bị cấm, nhãn/demo từ thông tin nội bộ, replay/ghi state, sửa physics/evaluator, cách ly `RESEARCH_ONLY`, hợp đồng action `(2, 9)`); báo cáo tiếng Việt với bằng chứng `file:dòng`.
  - `.claude/skills/nhat-ky/SKILL.md` (mới): skill chỉ người dùng gọi (`/nhat-ky <tên>`). Tự chèn thời gian kèm múi giờ, `git status`, 5 commit gần nhất và diff stat; hướng dẫn chèn mục mới dưới phần giới thiệu, không bịa thông tin, không tự commit.
  - `CLAUDE.md`: thêm hai dòng mô tả `rules-auditor` và `/nhat-ky`.
- **Lệnh/thử nghiệm:** Kiểm tra frontmatter YAML của hai file bằng `yaml.safe_load`; chạy thử từng lệnh `!` trong skill bằng bash trong container cloud.
- **Kết quả:** Frontmatter hợp lệ; các lệnh `!` chạy được. Hook `test_guard.py` không bị ảnh hưởng.
- **Kiểm tra:** Chưa gọi thử `rules-auditor` và `/nhat-ky` trong một phiên Claude Code thật; cả hai có hiệu lực từ phiên mở sau khi pull `main`.
- **Git:** Branch `claude/project-thread-f3x7lr` tạo lại từ `main` tại `fcaec71` (sau khi PR #2 đã merge). Commit, push và PR: xem lịch sử Git và PR tương ứng.
- **Ghi chú/việc tiếp theo:** Có thể chạy `rules-auditor` lần đầu trên `participant/step3_v16/` để có kết quả kiểm toán gốc cho bản v16. Các đề xuất còn lại: subagent `handoff-reviewer`, skill `/danh-gia-vm`, MCP context7.

## 2026-12-02 21:47 — Cài hook bảo vệ file lõi, chặn lệnh Git nguy hiểm và bổ sung CLAUDE.md

- **Mục tiêu:** Biến RULES.md mục 5, AGENTS.md Điều 11 và Điều 14.2 thành rào chắn kỹ thuật cho Claude Code, theo đề xuất từ skill `claude-automation-recommender` đã được người dùng đồng ý.
- **Phạm vi:** `.claude/`, `CLAUDE.md`, `.gitignore`, `README_NHAT_KY.md`. Không đụng code policy, evaluator hay cấu hình.
- **Thay đổi:**
  - `.claude/hooks/guard.py` (mới): hook `PreToolUse`. Chặn Edit/Write/MultiEdit/NotebookEdit vào `src/PhyRC_Sim/`, `config/`, `docs/competition/`; chặn lệnh shell ghi/xóa trong các thư mục đó (`sed -i`, redirect `>`, `rm`, `mv`, `tee`, `git checkout -- <file>`, `cp` có đích trong thư mục lõi); chặn `git push --force`/`-f`/`--force-with-lease`, `git reset --hard`, `git add .`/`-A`/`--all`. Đọc file và sao chép ra ngoài thư mục lõi vẫn được phép.
  - `.claude/settings.json` (mới): đăng ký hook cho các tool trên.
  - `.claude/hooks/test_guard.py` (mới): 27 ca thử chặn/cho phép.
  - `CLAUDE.md`: giữ `@AGENTS.md`, thêm ghi chú nhanh bằng tiếng Việt (file lõi, lệnh bị chặn, vai trò các tài liệu, lệnh chạy v16 trên VM).
  - `.gitignore`: thêm `.claude/settings.local.json`.
- **Lệnh/thử nghiệm:** `python3 .claude/hooks/test_guard.py` trong container cloud.
- **Kết quả:** 27/27 ca đạt.
- **Kiểm tra:** Mới kiểm tra offline bằng cách đưa JSON giả lập vào hook. Chưa kiểm tra hook trong một phiên Claude Code thật; hook có hiệu lực từ phiên mở sau khi file `.claude/settings.json` có trên máy. Hook dựa trên mẫu chuỗi nên không chặn được mọi cách ghi file (ví dụ script Python tự mở file), vì vậy quy định trong AGENTS.md vẫn là ràng buộc chính.
- **Git:** Branch `claude/project-thread-f3x7lr` tạo lại từ `main` tại `b21775d` (sau khi PR #1 đã merge). Commit, push và PR: xem lịch sử Git và PR tương ứng.
- **Ghi chú/việc tiếp theo:** Bước sau theo đề xuất: subagent `rules-auditor` và skill `/nhat-ky`.

## 2026-12-02 21:30 — Thêm Điều 14 vào AGENTS.md và tạo nhật ký hoạt động

- **Mục tiêu:** Theo yêu cầu của người dùng, bổ sung điều khoản tuyệt đối không vi phạm `docs/competition/RULES.md` khi nạp chấm điểm, đồng thời cho phép ngoại lệ có giới hạn trong nghiên cứu. Tạo `README_NHAT_KY.md` vì Điều 8 yêu cầu mà repo chưa có.
- **Phạm vi:** `AGENTS.md`, `README_NHAT_KY.md`. Không đụng code policy, evaluator hay cấu hình.
- **Thay đổi:**
  - `AGENTS.md`: thêm phần "BỔ SUNG HỢP ĐỒNG — TUÂN THỦ RULES.md KHI NỘP CHẤM ĐIỂM" với Điều 14 (14.1 bản nộp không có ngoại lệ, 14.2 điều kiện của ngoại lệ nghiên cứu với nhãn `RESEARCH_ONLY`, 14.3 kiểm tra trước khi nạp chấm điểm). Thêm một câu dẫn tới Điều 14 trong bảng Điều 3 và ghi rõ RULES.md cùng Điều 14 ở mục 1 của Điều 13.
  - `README_NHAT_KY.md`: tạo mới.
- **Lệnh/thử nghiệm:** Không chạy mô phỏng hay đánh giá.
- **Kết quả:** Hoàn tất sửa tài liệu.
- **Kiểm tra:** Đã xem `git diff` và chạy `git diff --cached --check`. Không có test code vì thay đổi chỉ là tài liệu.
- **Git:** Branch `claude/project-thread-f3x7lr`, tách từ `main` tại `ae2ab13`. Đã commit local `01fb4f5`. Lần push lúc 2026-12-02 21:22 (giờ Bangkok) thất bại với lỗi 403 vì Claude chưa có quyền ghi vào repo. Sau khi người dùng cấp quyền, push lúc 21:29 thành công: remote `claude/project-thread-f3x7lr` khớp commit local `79cfedf`. Mục này được cập nhật trong commit kế tiếp và mở pull request vào `main`.
- **Ghi chú/việc tiếp theo:**
  - `README.md` không cần cập nhật vì trạng thái tiến độ bài toán không đổi.
  - Mã test `test_roll_first_v16` (60 ca) không có trong repo; repo chỉ có log kết quả ở `participant/journal/v16-offline-tests.txt` (chạy 60 test trong 39,243 s, OK). Nếu muốn chạy lại test, cần đưa file test vào repo.
