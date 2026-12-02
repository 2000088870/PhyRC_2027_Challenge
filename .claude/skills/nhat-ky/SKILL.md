---
name: nhat-ky
description: Thêm một mục mới vào README_NHAT_KY.md đúng mẫu AGENTS.md Điều 8.2, tự điền thời gian, branch, commit và file đã đổi. Gọi bằng /nhat-ky <tên công việc ngắn>.
disable-model-invocation: true
argument-hint: "<tên công việc ngắn gọn>"
allowed-tools: Read, Edit, Bash(git status:*), Bash(git log:*), Bash(git diff:*), Bash(git branch:*), Bash(git rev-parse:*), Bash(git ls-remote:*), Bash(date:*)
---

# Ghi nhật ký hoạt động

Thêm một mục mới vào `README_NHAT_KY.md` cho công việc: **$ARGUMENTS**

## Trạng thái Git hiện tại

- Thời gian (giờ máy đang chạy, kèm múi giờ): !`date '+%Y-%m-%d %H:%M %z'`
- Branch và trạng thái: !`git status --short --branch`
- 5 commit gần nhất: !`git log -5 --oneline`
- File thay đổi chưa commit: !`git diff --stat HEAD`
- File thay đổi so với main: !`git diff --stat origin/main...HEAD`

## Cách làm

1. Đọc `README_NHAT_KY.md`. Mục mới chèn ngay sau đường kẻ `---` đầu tiên (sau phần giới thiệu), trên mục mới nhất hiện có.
2. Dùng đúng mẫu sau, viết bằng tiếng Việt, giữ nguyên tên file, lệnh và thuật ngữ kỹ thuật:

   ```markdown
   ## YYYY-MM-DD HH:MM — Tên công việc ngắn gọn

   - **Mục tiêu:** ...
   - **Phạm vi:** ...
   - **Thay đổi:** ... (đường dẫn file cụ thể)
   - **Lệnh/thử nghiệm:** ... (lệnh, seed, profile, checkpoint, điều kiện dừng nếu có)
   - **Kết quả:** ... (số liệu, đường dẫn log/output)
   - **Kiểm tra:** ... (test đã chạy và chưa chạy)
   - **Git:** branch ..., commit ..., trạng thái push ...
   - **Ghi chú/việc tiếp theo:** ...
   ```

3. Lấy thông tin từ cuộc hội thoại và trạng thái Git ở trên. Mục nào không có thông tin thì ghi rõ "Không có" hoặc "Chưa chạy", không bịa.
4. Quy tắc bắt buộc (AGENTS.md Điều 8.2 và 11.4):
   - Ghi sự thật, không ghi ý định như đã xong. Không ghi "đã test thành công" nếu chưa chạy test.
   - Phân biệt đúng: đã sửa local / đã commit / đã push. Chỉ ghi "đã push" khi `git ls-remote` xác nhận hash trên remote khớp local.
   - Nhiều seed: ghi số seed dự kiến, hoàn tất, lỗi và nơi lưu kết quả.
   - Run dùng thông tin bị RULES.md cấm để nghiên cứu: ghi nhãn `RESEARCH_ONLY` trong tiêu đề mục (AGENTS.md Điều 14.2).
   - Không chép log dài, không ghi token, mật khẩu hay thông tin đăng nhập.
5. Sau khi chèn, hiển thị lại mục vừa ghi cho người dùng. Không tự commit; việc commit theo quy trình AGENTS.md Điều 11.
