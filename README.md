# PhyRC 2027 · Hai robot phối hợp mặc áo cho ma-nơ-canh

Tôi tham gia **Phase 1 của PhyRC 2027** cùng nhóm phát triển policy điều khiển hai robot Stretch4 trong NVIDIA Isaac Sim. Mỗi robot giữ một phần chiếc áo. Khi một ngàm xoay hoặc nâng, mép vải mà robot kia đang nhắm tới có thể dịch chuyển. Phần tôi tham gia tập trung vào việc dùng ảnh RGB-D để căn ngàm, phân tích dữ liệu điều khiển tay và kiểm tra khi nào hai robot có thể chuyển sang thao tác tiếp theo.

Môi trường mô phỏng, tài sản 3D, giao diện điều khiển và bộ chấm điểm do [ban tổ chức PhyRC](https://github.com/rirolab/PhyRC_2027_Challenge) cung cấp. [Hướng dẫn chạy môi trường](CHALLENGE_GUIDE.md) · [Mã và ví dụ từ quá trình tham gia](participant/)

## Nhật ký phát triển phần gắp áo

| Giai đoạn | Điều nhóm đã sửa | Mốc quan sát |
|---|---|---|
| Step 1 · Tiếp cận | Dựng điểm 3D ở mép áo từ RGB-D và liên tục chỉnh vị trí hai ngàm đang mở. | Hai robot cùng giữ được tư thế chờ (`BOTH_READY`). |
| Step 2 · Căn mép | Bám lại đúng đoạn gấu khi camera cổ tay mất dấu, bổ sung depth từ camera đầu và kiểm tra tư thế trước khi bàn giao. | Các lượt VM v10–v12, v14 và v15 đều vào `ALIGNED`. |
| Step 3 · Hạ ngàm | Từ thử hạ rồi xoay, nhóm lần lượt sửa lỗi bàn giao, đo nhầm mép gấu và nhận nhầm điểm trên ngàm là vật cản. V16 thử xoay R0 trên cao rồi mới hạ. | V15 dừng ở −10,69°. V16 đạt 60/60 ca offline. Vị trí đầu ngàm so với vải còn cần xác nhận trên VM. |

[Đọc nhật ký Step 1 → Step 3 v16, gồm từng lần sửa và kết quả trên VM](participant/journal/grasp-development.md)

## Chạy policy Step 3 v16 trên VM

[Gói chạy v16 gồm 5 file](participant/step3_v16/). Bản thử này căn hai robot với mép áo, sau đó R0 xoay cổ tay và hạ ngàm theo độ cao đo được trong khi R1 giữ tư thế. Các mốc điểm ở phần tiến độ thuộc các lượt thử được mô tả riêng.

| File | Vai trò |
|---|---|
| `new_policy_closed_loop.py` | Điểm vào của evaluator. Hàm `load_policy` khởi tạo policy điều khiển hai robot. |
| `rgbd_servo.py` | Ước lượng hình học từ RGB-D và điều khiển robot khi tiếp cận, căn mép áo. |
| `step3_shell.py` | Nhận bàn giao từ pha căn chỉnh và điều khiển các chế độ thử của bước 3, gồm `roll-first-r0`. |
| `robot_depth.py` | Tính độ sâu dự kiến của các bộ phận robot để đối chiếu với ảnh depth trong các nhánh kiểm tra. |
| `static_robot_camera.json` | Chứa hiệu chuẩn tĩnh và dữ liệu hình học mà các mô-đun dùng khi tính toán. |

Từ thư mục chứa `run.sh` trên VM đã chuẩn bị môi trường PhyRC, chạy lệnh sau. Evaluator nhận đường dẫn file đầu vào và policy tìm bốn file còn lại trong cùng thư mục.

```bash
STRETCH4_STEP3_MODE=roll-first-r0 ./run.sh python /scripts/evaluate_policy.py \
  --policy /project/participant/step3_v16/new_policy_closed_loop.py \
  --profile actor_rgbd --seeds 0 --seconds 300 \
  --output /output/step3_v16_seed0
```

Khi nạp đúng chế độ, log hiển thị `[STEP3] step3-r0-roll-first-v16 mode=roll-first-r0`.

## Vì sao R0 dừng khi đang xoay ngàm?

![Năm góc nhìn tại thời điểm R0 dừng. Ảnh phóng to đánh dấu pixel và so sánh độ sâu đo được với bề mặt ngàm dự kiến.](participant/media/r0-wrist-roll.png)

Ở giây **32,475** của lượt thử v15, cổ tay R0 mới xoay tới **−10,69°** trên đường tới đích **−15°**. Camera đầu đo được một điểm gần hơn bề mặt ngàm dự kiến khoảng **6 mm**. Ngưỡng kiểm tra là **2 mm**, nên bộ điều khiển dừng vì nghi có vật cản trong vùng ngàm sắp quét qua. Đối chiếu log với ảnh cho thấy hai lần báo chạm xuất phát từ cùng một điểm 3D. Đây là ví dụ về cách nhóm lần từ một chuyển động bị dừng về đúng phép đo dẫn tới quyết định đó.

## Các phần tôi tham gia

| Công việc | Cách thực hiện và kết quả |
|---|---|
| Căn ngàm bằng RGB-D | Dùng độ sâu hợp lệ để dựng điểm 3D quanh mép áo, ước lượng mặt bàn rồi cập nhật chuyển động theo sai lệch giữa ngàm và mục tiêu. Bản thử đầu kiểm tra độ ổn định của hai robot trước khi báo sẵn sàng. [Mô-đun thử nghiệm ban đầu](participant/vision/rgbd_servo.py) |
| Phân tích dữ liệu teleop | Đối chiếu lệnh điều khiển với chuyển động khớp đo được để tìm các đoạn chỉnh cổ tay hoặc thu cánh tay trước khi hạ ngàm. Trong 31 episode đã xử lý, bộ lọc chọn được 8 đoạn thuộc 5 episode để xem lại ảnh. [Công cụ lọc HDF5](participant/data/filter_prelower_teleop.py) |
| Kiểm thử policy theo từng pha | Tách pha gắp–nâng–giữ để chạy riêng, đối chiếu hành vi của R0 và R1 khi mất dấu mép áo. Bộ kiểm thử offline cho nhánh phục hồi khi căn ngàm ghi nhận 111/111 ca đạt, có phát lại 7 ảnh chụp trạng thái từ mô phỏng. |
| Kiểm tra chuyển bước | Rà soát chuỗi mang và xỏ áo, tìm được trường hợp robot còn cách đích nhưng bộ đếm thời gian đã cho sang bước sau. Phần đang phát triển là xác nhận tư thế và giữ ổn định trước khi bàn giao. |

## Tiến độ thử nghiệm

- **Điều khiển tay (teleop)** từng có một lượt mặc áo đạt 50/50.
- **Policy dùng camera** được ghi nhận ở mức 15/50 trong nhật ký thử nghiệm ngày 28/11/2026.
- **Chạy tiếp từ trạng thái đã lưu** từng ghi nhận 30/50 trên seed 43 trong thử nghiệm phát triển với cấu hình ma sát riêng.

Các điểm trên thuộc những điều kiện chạy khác nhau. Kết quả mặc áo tự động từ đầu trên nhiều seed vẫn đang được kiểm chứng.

## Chạy thử bộ lọc dữ liệu

Với Python đã cài `numpy` và `h5py`, trỏ `--data` tới thư mục chứa bản ghi `policy.hdf5` của PhyRC. Công cụ xuất chỉ số khung hình đầu và cuối để người đọc so lại ảnh trước và sau chuyển động.

```bash
python participant/data/filter_prelower_teleop.py --data ./recordings --output ./prelower_review.json
```

**Công nghệ sử dụng** · Python, NumPy, HDF5, RGB-D, NVIDIA Isaac Sim, Docker.
