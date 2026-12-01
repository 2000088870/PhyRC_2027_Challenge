# Nhật ký phát triển phần gắp áo · Step 1 đến Step 3 v16

Để gắp gấu áo đang nằm trên bàn, hai robot cần nhìn thấy cùng một đoạn vải qua nhiều khung hình, đưa ngàm mở tới đúng phía và hạ đầu ngàm tới độ cao có thể luồn vào. Nhật ký ghi lại các lần nhóm sửa từng phần của quá trình đó. R0 và R1 là hai robot Stretch4. *Roll* là chuyển động xoay cổ tay quanh trục dọc. Các thời điểm dưới đây tính theo giây mô phỏng.

## Step 1 · Tìm hai điểm chờ trước khi gắp

Sau khi hai robot đến bàn và mở ngàm, nhóm dùng ảnh màu để tìm mép áo và dùng depth hợp lệ để dựng lại vị trí 3D. Policy ước lượng mặt bàn, so vị trí ngàm với mục tiêu, dịch một đoạn nhỏ rồi đo lại. Trong bản đầu, cả hai bên phải giữ sai lệch dưới 1,8 cm liên tục 0,6 giây để báo `BOTH_READY`. Nếu mép mất khỏi ảnh hoặc ngàm trôi, robot phải xác nhận lại.

Bản v2 của Step 1 thêm kiểm tra khả năng tiếp cận cả hai góc gấu trước khi vào tư thế chờ. Bản v3 đưa giới hạn khớp và tốc độ điều khiển vào hiệu chuẩn, sau đó nhóm thử đảo chiều roll thành R0 −45° và R1 +45° để khảo sát hướng tiếp cận. [Mã điều khiển RGB-D giai đoạn đầu](../vision/rgbd_servo.py)

## Step 2 · Giữ được mép áo trong lúc căn ngàm

Trên seed 0, bản recovery-v2 lần đầu báo `ALIGNED` ở 30,425 s rồi thu hồi cờ sáu lần trước 52,775 s. Hai robot gặp hai vấn đề khác nhau. Với R0, hướng mép ước lượng từ ảnh thay đổi vài độ dù ngàm gần như đứng yên. Với R1, vùng cần đo rơi ngoài ảnh cổ tay và phép lấy mẫu thưa trên ảnh đầu bỏ sót những điểm mặt bàn còn nhìn thấy.

Nhóm thử theo dõi mép bằng depth mới, quan sát lại khi vùng vải bị che và lấy thêm mẫu ở vùng bàn đang thiếu. Bộ thử recovery-v2 ghi nhận 111/111 ca offline đạt, trong đó có phát lại bảy snapshot đã ghi. Ở bản staging, điều kiện bàn giao được định nghĩa cụ thể hơn: hai ngàm mở đứng ổn định ở phía trên và bên ngoài gấu. Từ đó Step 3 nhận vùng áo đã chọn và tự đo đường hạ.

## Các lượt sửa và kết quả quan sát

| Mốc | Thay đổi | Kết quả và việc còn lại |
|---|---|---|
| Step 1 | Giữ luồng quét, di chuyển và mở ngàm. Dùng RGB-D dựng điểm 3D ở mép áo, ước lượng mặt bàn và điều khiển theo sai lệch đo lại. | Bản đầu kết thúc ở `BOTH_READY` khi hai robot ổn định với ngàm mở. Lượt v10–v12, v14 và v15 đều ghi nhận Step 1 hoàn tất. |
| Step 2 | Thử nhận diện, theo dõi và khôi phục mép áo từ depth mới. Sau đó tách `ALIGNED` thành điều kiện hai robot đứng ổn định ở vùng chờ phía trên, bên ngoài gấu áo. | Các lượt v10–v12, v14 và v15 đều vào `ALIGNED`. Step 3 nhận tư thế và vùng áo để đo lại trước khi hạ. |
| Step 3 ban đầu | Ghi snapshot đồng bộ lúc hai ngàm ở vùng chờ và khi xoay. Dựng vùng không gian ngàm sẽ đi qua để kiểm tra trước khi hạ. | Nhóm có thể phát lại một tư thế và tìm điểm depth nào đã làm policy dừng. |
| v2–v3 · Hạ ngắn và kiểm tra biên | V2 thử hạ một đoạn ngắn trước khi roll. V3 đối chiếu các điểm sát biên với tia nhìn của camera và chuyển động dự kiến của ngàm. | Ở khung 30,175 s của lượt 143659, một điểm depth cách mặt bên hộp bảo vệ cổ tay chỉ khoảng 0,004 mm. Kiểm tra biên cũ đã tính điểm đó vào đường quét. |
| v4 · Xoay khi ngàm mở | Cập nhật cách tính bán kính quét theo trạng thái mở ngàm và vị trí thực đo khi bắt đầu thử chuyển động. | Bộ kiểm thử offline dành 30 ca cho pha xoay và các tình huống bị chặn. |
| v5 · Bàn giao khi chưa xoay | Cho phép xác minh vùng gấu bằng camera đầu khi camera cổ tay chưa thấy ở tư thế này. | Trong lượt 065659 trước bản vá, sai lệch chỉ 1,3–1,6 mm nhưng policy hết thời gian xác minh ở 30,175 s. Những lượt sau đã đi qua bàn giao và phát lệnh Step 3. |
| v6 | Thử góc nhìn bằng roll nhỏ, rút tay hoặc yaw/pitch. Dùng cờ lệnh thực sự đã cấp để tránh hiểu sai lệch target rất nhỏ thành chuyển động đã bắt đầu. | Lượt VM kết thúc `S3_VIEW_EXHAUSTED` khi vùng dưới ngàm còn thiếu bằng chứng depth. |
| v7 | Quét bàn và gấu khi còn cao, hạ một đoạn ngắn, roll theo các mốc đến −45°, rồi hạ cuối. | Lượt VM với ngân sách 300 s đã qua roll và vào `S3_VERIFY`. Ảnh ở 108,08 s cho thấy R0 đã hạ, với khoảng hở theo hộp bao khoảng 9,97 mm. Chưa xác nhận được khe gấu. |
| v8 | Tách khoảng hở thấp nhất của cụm khỏi độ cao tại cửa luồn. Dùng hình học bề mặt đầu ngàm và đối chiếu RGB-D sau roll. | VM `S3_JAW_SWEEP_BLOCKED` ở 37,875 s, rồi `S3_HANDOFF_POSE_LOST` ở 37,925 s. Lỗi chuyển trạng thái khiến góc đang roll bị so với tư thế bàn giao ban đầu. |
| v9 | Thêm đo lại khi roll vướng depth và giữ tư thế khi chờ. | VM dừng sớm hơn v8 ở `S3_HEM_MOVED_RESCAN` tại 31,175 s. Wrist chọn vùng vải khác trong khi head vẫn thấy vùng đang theo dõi. |
| v10 | Ghép vùng gấu theo vị trí trước khi chọn camera. Cho qua pixel nhập nhằng lẻ sát ngàm khi roll và xét cụm từ hai pixel. | VM xác nhận roll ở 38,475 s, vào `S3_VERIFY` ở 75,775 s với khoảng hở khoảng 10 mm. Còn `S3_HEM_APERTURE_UNVERIFIED` hoặc `S3_HEM_HEIGHT_SPREAD`. |
| v11 | Đổi mốc khoảng hở của cả cụm xuống 5 mm, ghi bộ phận giới hạn bước hạ và thử đo dải tối giữa hai mép bằng RGB-D. | VM xác nhận roll ở 38,625 s và vào `S3_VERIFY` ở 69,775 s. Cổ tay giới hạn bước hạ ở tư thế bàn giao của lượt này. Độ cao đầu ngàm so với mép áo vẫn chưa được xác nhận. |
| v12 | Dùng bề mặt robot đã xoay để tính khoảng hở với bàn sau khi roll ổn định. | VM xác nhận roll ở 38,475 s và bắt đầu hạ cuối. Một điểm sát thanh ngàm làm `S3_JAW_SWEEP_BLOCKED` ở 61,275 s. Phản hồi giữ đế bị mất khi HOLD, sau đó báo `S3_HANDOFF_POSE_LOST` ở 63,975 s. |
| v13 | Giữ phản hồi vị trí hai đế qua HOLD/STOP, giữ nguồn khoảng hở sau roll, áp dụng quy tắc điểm lẻ và cụm cho hạ cuối. | Phát lại lỗi v12 cho phép tiếp tục hạ. Kiểm tra offline xác nhận lệnh giữ đế qua nhiều nhịp. Chưa có kết quả VM riêng trong nhật ký này. |
| v14 | Đối chiếu depth quan sát với bề mặt robot dựng từ động học và hình học tĩnh. Kế thừa các bản vá giữ đế của v13. | VM `S3_ROLL_DEPTH_PERSISTENT` ở 31,025 s, tại khoảng −3,44°. Tia tâm của một pixel ở rìa thanh ngàm hụt hình học dự kiến. |
| v15 | Thêm tia lệch trong cùng pixel để nhận diện bề mặt mỏng ở rìa ngàm. Thêm đo lại trước khi giữ vì điểm depth lẻ. | Phát lại xử lý được pixel gây dừng v14. VM v15 gặp ca `S3_JAW_SWEEP_BLOCKED` ở 32,475 s, tại khoảng −10,69°. R0 chưa qua roll. |
| **v16** | Tách chế độ thử `roll-first-r0`. R0 giữ nguyên độ cao bàn giao và roll đến −45° trước, rồi chọn đích hạ theo đầu ngàm dưới và độ cao gấu tương đối với bàn. R1 giữ mốc bàn giao. | **60/60 ca offline đạt**. Phát lại hai khung v15, gồm khung gây HOLD, cho lệnh roll −0,16 rad/s và lift 0. Chưa có lượt VM v16 để xác nhận toàn bộ chuyển động. |

## V16 · Tiêu chí để đánh giá lượt chạy kế tiếp

1. **Xoay tại độ cao bàn giao.** R0 giữ lift và xoay đến −45° trong khi R1 giữ tư thế. Ba mẫu liên tiếp phải cho thấy góc nằm trong ±1° và tốc độ roll dưới 0,02 rad/s trước khi policy phát `S3_ROLL_COMPLETE`.
2. **Đọc nguồn độ cao.** Khi thấy hai mép gấu, policy lấy trung điểm. Khi chỉ thấy một mép, nó dùng độ cao cục bộ. Khi bị che, nó dùng độ cao bề mặt đã ghi ở Step 2. Vì vậy cần đọc `hem_height_source` cùng ảnh lúc chốt đích.
3. **Đối chiếu đầu ngàm với vải.** Sau roll, R0 hạ tối đa 3 mm/s rồi giảm còn 1 mm/s trong 10 mm cuối. Cờ `S3_TIP_HEIGHT_REACHED` xác nhận đầu ngàm đã tới độ cao đã chọn. Ảnh cuối mới cho biết đầu ngàm nằm ở đâu so với hai mép. Luồn ngàm, đóng kẹp và nâng vải là các thao tác tiếp theo cần kiểm chứng.

Trong 60 ca offline v16, 10 ca kiểm tra bàn giao và roll, 50 ca kiểm tra hạ. Sai số độ cao cuối lớn nhất trên mô hình là **0,650 mm**. Bằng chứng hiện có cho v16 gồm bộ test này, phát lại các khung hình cũ và kiểm tra nạp policy. Việc xác nhận tiếp xúc với vải cần một lượt Isaac Sim đầy đủ. [Kết quả từng ca](v16-offline-tests.txt) · [Bộ chạy v16](../step3_v16/) · [Ảnh phân tích lần dừng v15](../media/r0-wrist-roll.png)

## Công việc hỗ trợ quá trình gắp

- **Dữ liệu mẫu.** Nhóm lọc các thao tác thu tay, yaw và roll trước khi hạ ngàm từ bản ghi điều khiển tay. Công cụ chọn 8 đoạn thuộc 5 trong 31 episode đã xử lý để xem lại bằng ảnh. [Bộ lọc HDF5](../data/filter_prelower_teleop.py)
- **Kiểm tra theo pha.** Ở nhánh thử gắp–nâng–giữ, nhóm tách pha pickup để có thể chạy từng seed và dừng khi cả hai bộ điều khiển ở `HOLD` hơn 3,5 giây. Khi đánh giá, trạng thái điều khiển được đối chiếu với bằng chứng vật lý để xác nhận áo có còn trong ngàm.
- **Bàn giao sang các thao tác sau.** Khi rà chuỗi mang và xỏ áo, nhóm tìm thấy trường hợp hết thời gian dù robot còn cách đích. Điều kiện vị trí thực đo và thời gian giữ ổn định trở thành trọng tâm của phần kiểm tra chuyển bước.

[Trở về trang dự án](../../README.md)
