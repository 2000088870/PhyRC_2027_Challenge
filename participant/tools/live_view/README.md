# Xem ảnh camera và log gần thời gian thực khi VM đang chạy

## Hai tầng khác nhau, đừng nhầm

| Tầng | Ai quyết định | Tần số |
|---|---|---|
| **Policy chụp ảnh** (ghi PNG vào `output/anh/lan_*/`) | Code policy | v16 gốc: 5 s mô phỏng/ảnh, 2 s ở pha theo dõi, cộng các sự kiện (đổi pha, roll đổi ≥ 10°, sweep đổi). Bản **`step3_v16_snapchg`**: thêm chụp **khi ảnh camera thay đổi**, tối đa 4 ảnh/giây mô phỏng. |
| **Watcher chép ảnh ra chỗ xem** (`vm_live_watch.sh`) | Script này | Quét mỗi **1 s thời gian thực**, chép **mọi** ảnh mới theo thứ tự, không bỏ ảnh nào. |

Watcher không tạo ảnh. Muốn có nhiều ảnh hơn khi camera thay đổi thì phải chạy policy bản `snapchg`.

## Điều kiện "ảnh camera thay đổi" (bản `step3_v16_snapchg`)

Sau khi policy tính xong action ở mỗi bước, nếu bước đó chưa có lý do chụp nào khác:

1. Lấy ảnh RGB của từng camera trong `obs['rgb']`, lấy mẫu thưa 1/8 mỗi chiều, chuyển sang xám.
2. So với ảnh xám của lần chụp gần nhất: pixel được coi là đổi nếu lệch quá **12** mức xám.
3. Nếu ở một camera bất kỳ có ít nhất **2 %** pixel đổi, và đã qua ít nhất **0,25 s mô phỏng** kể từ ảnh "thay đổi" trước, thì chụp. Tên file là `tXXXX.XX_IMAGE_CHANGED_C<số camera>.png`, ví dụ `t0061.25_IMAGE_CHANGED_C02.png` (camera 0 và 2 đổi).

Các ngưỡng là giả thuyết ban đầu, đặt ở đầu `participant/step3_v16_snapchg/new_policy_closed_loop.py` (`IMAGE_CHANGE_*`). Log khởi động in dòng `[SNAPSHOT] image-change-v1 ...` với các ngưỡng đang dùng. Phép so sánh chỉ đọc quan sát công khai, chạy sau khi action đã tính, nên không đổi hành vi robot. Bốn file còn lại giống byte với `participant/step3_v16/`. Mỗi lần so sánh tốn khoảng 0,2 ms; mỗi ảnh PNG lưu thêm làm chậm thời gian thực, không đổi thời gian mô phỏng.

## Quy trình xem realtime (phương án a, trên VM)

1. **Pull repo trên VM:** `cd /home/nguyenchianh7777/PhyRC_2027_Challenge && git pull --ff-only`.
2. **Mở tmux và chạy policy** (cửa sổ `run`): lệnh đầy đủ ở `participant/handoff/viec1-chay-thu-v16-xem-anh.md`, bước 1.
3. **Mở cửa sổ thứ hai** (`Ctrl+B` rồi `C`) và chạy watcher:
   ```bash
   cd /home/nguyenchianh7777/PhyRC_2027_Challenge
   bash participant/tools/live_view/vm_live_watch.sh
   ```
4. **Xem:**
   - pannacotta: trong VS Code mở `~/phyrc_live/latest.png` (tự làm mới khi file đổi) và `~/phyrc_live/status.md`. Muốn xem lại cả chuỗi thì mở thư mục `~/phyrc_live/history/`.
   - Claude trong VS Code: đọc `~/phyrc_live/new_images.txt` để biết ảnh nào vừa có, đọc `status.md` và `latest.png` bằng Read.
5. **Dừng:** khi log có `FINAL SCORE` hoặc `RUN_EXIT=`, nhấn `Ctrl+C` ở cửa sổ watcher.

Nội dung `~/phyrc_live/`:

| File | Nội dung |
|---|---|
| `latest.png` | Ảnh RGB (dải các camera, có đánh dấu) mới nhất mà policy vừa lưu, bất kể lý do chụp |
| `latest_depth.png` | Ảnh depth mới nhất (chỉ có ở các mốc policy lưu cả depth) |
| `history/` | Mọi ảnh RGB mới theo thứ tự, giữ 400 ảnh gần nhất (`KEEP`) |
| `new_images.txt` | Ảnh mới ở lần quét vừa rồi |
| `status.md` | File log, thư mục ảnh, ảnh mới nhất, số ảnh, thời gian mô phỏng, mốc `[STEP3]`/`S3_*`/lỗi, 5 dòng cuối log |

Biến môi trường của watcher: `INTERVAL` (giây, mặc định 1), `LIVE_DIR` (mặc định `~/phyrc_live`), `KEEP` (mặc định 400), `ONCE=1` (quét một lần rồi thoát). Watcher nhớ ảnh đã chép trong `~/phyrc_live/.seen`, nên khởi động lại không chép trùng.

## Dự phòng: xem trên Windows

`pull_live.ps1` kéo `~/phyrc_live` về `C:\PhyRC_live` qua host SSH của VS Code (`-HostAlias gcp-newmain`). Không cần nếu dùng phương án a.

## Đã kiểm tra

- `vm_live_watch.sh`: thử `ONCE=1` trong container cloud với `output/` giả. Chép đủ mọi PNG mới (kể cả tên `IMAGE_CHANGED_*`, không chỉ `*_rgb.png`), lần quét sau chỉ chép ảnh mới. Chưa chạy trên VM.
- `image_signature`/`changed_cameras`: thử với ảnh ngẫu nhiên 256×256: ảnh giống hệt hoặc nhiễu ±5 không kích hoạt; vùng 60×60 px đổi ở camera 2 kích hoạt đúng `[2]`; vùng 20×20 px (0,6 %) không kích hoạt. Chưa chạy trong Isaac Sim.
