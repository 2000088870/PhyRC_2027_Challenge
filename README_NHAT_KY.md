# Nhật ký hoạt động PhyRC 2027

Tệp này là nhật ký hoạt động theo thời gian theo Điều 8.2 của `AGENTS.md`: mỗi lần sửa file, chạy thử nghiệm, đổi cấu hình, commit hoặc push đều được ghi lại tại đây. Mục mới nhất nằm trên cùng.

Phân biệt với các tài liệu khác:

- `README.md`: báo cáo tiến độ tổng quan của bài toán (Điều 8.1).
- `participant/journal/grasp-development.md`: nhật ký kỹ thuật chi tiết của phần gắp áo từ Step 1 đến Step 3 v16, viết trước khi có tệp này. Giữ nguyên làm tài liệu tham khảo; các hoạt động mới ghi tại đây và dẫn link sang đó khi cần.
- Các run có dùng thông tin bị RULES.md cấm cho mục đích nghiên cứu phải ghi nhãn `RESEARCH_ONLY` trong mục nhật ký (Điều 14).

---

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
