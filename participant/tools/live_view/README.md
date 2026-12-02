# Xem ảnh và log của lượt chạy VM gần thời gian thực

Mục đích: trong lúc Isaac Sim chạy policy trên VM (thường 5–15 phút thực cho 300 s mô phỏng), pannacotta và Claude đều xem được ảnh RGB-D mới nhất mà policy lưu ra và các mốc quan trọng trong log, không phải đợi chạy xong mới tải về.

Hai script chỉ **đọc** thư mục `output/` của evaluator. Chúng không nạp vào policy, không đổi action, không ảnh hưởng điểm (RULES.md không liên quan).

## Luồng dữ liệu

```
VM: policy ghi output/anh/lan_*/tXXXX_rgb.png + output/<run>.log
 └─ vm_live_watch.sh (tmux cửa sổ 2, mỗi 10 s)
      └─ ~/phyrc_live/{latest_rgb.png, latest_depth.png, status.md, history/}
           ├─ pannacotta: mở trực tiếp trong VS Code Remote-SSH (ảnh tự làm mới khi file đổi)
           └─ pull_live.ps1 trên Windows (scp mỗi 10 s, dùng ~/.ssh/config của VS Code)
                └─ C:\PhyRC_live\  ← Claude đọc thư mục này qua quyền truy cập thư mục trên máy Windows
```

## Bước 1 · Trên VM (terminal VS Code Remote-SSH)

Cửa sổ tmux thứ nhất chạy policy như bình thường (xem `README.md` gốc, mục chạy v16). Mở cửa sổ thứ hai trong cùng phiên bằng `Ctrl+B` rồi `C`, sau đó:

```bash
cd /home/nguyenchianh7777/PhyRC_2027_Challenge
bash participant/tools/live_view/vm_live_watch.sh
```

Chuyển qua lại giữa hai cửa sổ bằng `Ctrl+B` rồi `0` / `1`. Trong VS Code, mở `~/phyrc_live/latest_rgb.png` và `~/phyrc_live/status.md`; VS Code tự tải lại khi file thay đổi.

Biến môi trường tùy chọn: `INTERVAL` (giây, mặc định 10), `LIVE_DIR` (mặc định `~/phyrc_live`), `KEEP` (số ảnh giữ trong `history/`, mặc định 40), `ONCE=1` (chạy một lần rồi thoát, dùng để thử).

`status.md` gồm: file log đang ghi, thư mục `lan_*`, ảnh mới nhất, số ảnh, thời gian mô phỏng gần nhất (trường `t` của dòng `[RGBD]`), tiến trình còn chạy hay không, 25 dòng mốc gần nhất (`[STEP3]`, `S3_*`, `BOTH_*`, `FINAL SCORE`, lỗi) và 5 dòng cuối log.

## Bước 2 · Trên Windows (để Claude cùng xem)

Mở PowerShell, thay `<host>` bằng tên host mà VS Code dùng trong `C:\Users\<user>\.ssh\config`:

```powershell
cd <thư mục repo trên Windows>\participant\tools\live_view
powershell -ExecutionPolicy Bypass -File pull_live.ps1 -HostAlias <host>
```

Script cần SSH đăng nhập bằng key (không hỏi mật khẩu). Nếu `scp` báo `Permission denied`, VS Code đang đăng nhập bằng mật khẩu và cần thêm key trước.

Sau đó cấp cho Claude quyền đọc thư mục `C:\PhyRC_live` trên máy Windows. Claude đọc `status.md` và `latest_rgb.png` theo chu kỳ để theo dõi các mốc như `S3_ROLL_COMPLETE`, `S3_TIP_HEIGHT_REACHED`.

## Đã kiểm tra

- `vm_live_watch.sh`: thử trong container cloud với thư mục `output/` giả (2 bộ ảnh, 1 log), `ONCE=1`; tạo đúng `latest_*.png`, `history/` và `status.md`. Chưa chạy trên VM thật.
- `pull_live.ps1`: chưa chạy trên Windows.
