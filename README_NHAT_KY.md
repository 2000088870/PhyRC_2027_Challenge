# Nhật ký hoạt động PhyRC 2027

Tệp này là nhật ký hoạt động theo thời gian theo Điều 8.2 của `AGENTS.md`: mỗi lần sửa file, chạy thử nghiệm, đổi cấu hình, commit hoặc push đều được ghi lại tại đây. Mục mới nhất nằm trên cùng.

Phân biệt với các tài liệu khác:

- `README.md`: báo cáo tiến độ tổng quan của bài toán (Điều 8.1).
- `participant/journal/grasp-development.md`: nhật ký kỹ thuật chi tiết của phần gắp áo từ Step 1 đến Step 3 v16, viết trước khi có tệp này. Giữ nguyên làm tài liệu tham khảo; các hoạt động mới ghi tại đây và dẫn link sang đó khi cần.
- Các run có dùng thông tin bị RULES.md cấm cho mục đích nghiên cứu phải ghi nhãn `RESEARCH_ONLY` trong mục nhật ký (Điều 14).

---

## 2026-12-03 04:20 UTC — Bổ sung `.gitignore` cho thư mục dữ liệu dùng chung và file lớn

- **Mục tiêu:** Để repo chạy được từ một worktree riêng (`/home/leanh8102007pc/PhyRC_panna`) mà không kéo dữ liệu lớn hay symlink vào Git, và để lượt chạy VM sắp tới gắn với một commit sạch (không bị đánh dấu dirty).
- **Phạm vi:** Chỉ `.gitignore` và `README_NHAT_KY.md`. Không sửa policy, `src/`, `config/`, `docs/competition/`.
- **Thay đổi:**
  - `.gitignore`: thêm `/cache`, `/.runtime`, `/output`, `/.venv`, `/assets/downloads` (không có dấu `/` cuối để khớp cả symlink; mẫu cũ có `/` cuối chỉ khớp thư mục thật). Thêm `*.tar.gz`, `*.zip`, `*.pt`, `*.pth`, `*.ckpt`, `*.onnx`, `*.backup*`, `*.csvx`, `/participant/.deps`, `.pytest_cache/`, `.mypy_cache/`.
  - Môi trường (không nằm trong Git): worktree tạo bằng `git worktree add` từ `panna/main`, đã cập nhật nhanh (fast-forward) tới `claude/project-thread-p9ztrx` để có `participant/step3_v16_snapchg/`. `cache`, `output`, `.runtime`, `.venv`, `assets/downloads` là symlink tới thư mục dùng chung `/home/nguyenchianh7777/PhyRC_2027_Challenge`.
- **Lệnh/thử nghiệm:** `git check-ignore` trên 10 đường dẫn mẫu; `git ls-files` tìm file đang theo dõi trùng mẫu mới; `git status`. Không chạy mô phỏng.
- **Kết quả:** Cả 10 đường dẫn mẫu đều bị bỏ qua đúng. Không có file đang theo dõi nào trùng mẫu mới. Đã đối chiếu sha256: 5 file runtime ở gốc thư mục chung giống `participant/step3_v16/`; 4 file con của `step3_v16_snapchg` giống byte `step3_v16`, chỉ `new_policy_closed_loop.py` khác.
- **Kiểm tra:** Đã chạy `py_compile` cho 4 file Python của `step3_v16_snapchg`. Chưa chạy Isaac Sim, chưa chạy `vm_live_watch.sh` trên VM, chưa gọi `rules-auditor` (lượt tới là chẩn đoán).
- **Git:** Branch `claude/dong-bo-vm-1202` (tách từ `claude/project-thread-p9ztrx` tại `1598e4a`). Commit và push: xem lịch sử Git và trạng thái remote `panna`.
- **Ghi chú/việc tiếp theo:** pannacotta chốt thời gian chạy rồi chạy một lượt `step3_v16_snapchg` seed 0 (300 s mô phỏng). Log các lượt v10–v15 cho thấy mỗi lượt mất khoảng 52–72 phút thực, nên không dùng con số "5–15 phút" trong `participant/tools/live_view/README.md`. Ghi chú tương tự cần sửa trong README đó khi có số đo của lượt mới.

## 2026-12-03 11:20 — Chụp ảnh khi ảnh camera thay đổi và sửa watcher chép mọi ảnh mới

- **Mục tiêu:** pannacotta phản hồi: quy trình xem realtime chưa rõ, và tần số chụp không nên cố định mà phải chụp khi ảnh camera thay đổi. Chưa chốt, pannacotta cần đọc trước.
- **Phạm vi:** `participant/step3_v16_snapchg/` (mới), `participant/tools/live_view/`, `participant/handoff/viec1-chay-thu-v16-xem-anh.md`, `CLAUDE.md`, `README.md`, `README_NHAT_KY.md`. `participant/step3_v16/` giữ nguyên làm baseline.
- **Thay đổi:**
  - Đọc lại code v16: policy chụp mỗi 5 s mô phỏng (2 s ở pha theo dõi, 5 s khi `S3_HOLD`/`S3_STOP`) cộng các sự kiện. Con số 10 s trước đây là chu kỳ quét của watcher, không phải tần số chụp. Phát hiện lỗi của watcher bản trước: chỉ nhận `*_rgb.png` và chỉ chép ảnh mới nhất, nên bỏ sót ảnh có tên `tXXXX.X_<TAG>.png` và các ảnh giữa hai lần quét.
  - `participant/step3_v16_snapchg/` (mới): chép 5 file v16; 4 file con giống byte. `new_policy_closed_loop.py` thêm `image_signature`/`changed_cameras` và hằng `IMAGE_CHANGE_*` (lấy mẫu 1/8, lệch > 12 mức xám, ≥ 2 % pixel ở một camera, cách nhau ≥ 0,25 s mô phỏng). Chỉ đọc `obs['rgb']`, chạy sau khi tính action. Tên ảnh `tXXXX.XX_IMAGE_CHANGED_C<camera>.png`; ảnh định kỳ ngoài pha theo dõi đổi sang 2 chữ số thập phân. Log in `[SNAPSHOT] image-change-v1 ...`.
  - `vm_live_watch.sh`: quét 1 s, chép mọi PNG mới theo thứ tự vào `history/` (giữ 400), `latest.png` thay `latest_rgb.png`, thêm `new_images.txt`, nhớ ảnh đã chép trong `.seen`.
  - `participant/tools/live_view/README.md`: viết lại, tách rõ tầng policy chụp và tầng watcher, quy trình 5 bước.
  - File bàn giao: đổi sang `step3_v16_snapchg`, thêm trạng thái "chờ pannacotta chốt", thêm việc đo số ảnh `IMAGE_CHANGED_*` để chỉnh ngưỡng.
- **Lệnh/thử nghiệm:** `python3 -m py_compile`; `cmp` 4 file con với v16; thử `changed_cameras` với ảnh ngẫu nhiên 5×256×256 (giống hệt, nhiễu ±5, vùng 60×60, vùng 20×20); thử watcher `ONCE=1` hai lần trên `output/` giả.
- **Kết quả:** Giống hệt và nhiễu ±5 → không chụp; vùng 60×60 ở camera 2 → `[2]`; vùng 20×20 (0,6 %) → không chụp; ~0,2 ms/lần so sánh. Watcher chép đủ 4 ảnh (kể cả tên `IMAGE_CHANGED_*`), lần sau chỉ chép ảnh mới.
- **Kiểm tra:** Chưa chạy `step3_v16_snapchg` trong Isaac Sim, chưa chạy watcher trên VM. Chưa gọi `rules-auditor` (lượt dự kiến là chẩn đoán, không dùng làm điểm).
- **Git:** Branch `claude/project-thread-p9ztrx` tạo lại từ `main` tại `a961a88`. Commit, push và PR: xem lịch sử Git.
- **Ghi chú/việc tiếp theo:** Chờ pannacotta đọc và chốt trước khi merge và giao Claude trên VM chạy. Ngưỡng `IMAGE_CHANGE_*` cần chỉnh theo số ảnh thực tế ở lượt VM đầu tiên.

## 2026-12-02 23:05 — Chốt xem ảnh phương án (a) và bàn giao Việc 1a cho Claude trên VM

- **Mục tiêu:** pannacotta chọn phương án (a): Claude Code trong VS Code trên VM tự đọc `~/phyrc_live/`. Giao cho phiên đó chạy thử v16 seed 0 một lần và theo dõi ảnh realtime, làm theo repo trên GitHub.
- **Phạm vi:** `participant/handoff/` (mới), `CLAUDE.md`, `README.md`, `README_NHAT_KY.md`. Không sửa policy.
- **Thay đổi:**
  - `participant/handoff/viec1-chay-thu-v16-xem-anh.md` (mới): bối cảnh, kiểm tra repo và hash, lệnh tmux chạy 1 lượt (cửa sổ `run` + cửa sổ `live`), vòng theo dõi `status.md`/`latest_rgb.png` mỗi ~60 s, ghi `output/<run>_notes.md`, ghi nhật ký, mở PR, dấu hiệu nghiệm thu.
  - `CLAUDE.md`: thêm bước 0, đọc việc được giao trong `participant/handoff/`.
  - `README.md`: cập nhật hai dòng trạng thái trong mục "Đang làm".
- **Lệnh/thử nghiệm:** Không chạy thử nghiệm mới. pannacotta báo đã tự kiểm tra 5 file runtime ở gốc repo trên VM là bản v16 (chưa có hash trong nhật ký; phiên VM sẽ ghi).
- **Kết quả:** Tài liệu bàn giao sẵn sàng.
- **Kiểm tra:** Lệnh tmux trong file bàn giao chưa chạy thử trên VM.
- **Git:** Branch `claude/project-thread-p9ztrx`, PR #4. Commit, push và merge: xem lịch sử Git.
- **Ghi chú/việc tiếp theo:** Phiên Claude trên VM thực hiện Việc 1a và ghi kết quả.

## 2026-12-02 22:23 — Bắt đầu Việc 1 (nâng áo, giữ 5 s): lệnh chạy v16 và công cụ xem ảnh VM gần realtime

- **Mục tiêu:** Chuẩn bị chạy `participant/step3_v16/` trên VM làm điểm xuất phát cho Việc 1 (hai robot gắp, nâng áo lên không trung, giữ trên 5 s), và để pannacotta lẫn Claude xem được PNG/log trong lúc VM đang chạy.
- **Phạm vi:** `participant/tools/live_view/` (mới), `README.md`, `README_NHAT_KY.md`. Không sửa policy, evaluator, cấu hình.
- **Thay đổi:**
  - `participant/tools/live_view/vm_live_watch.sh` (mới): chạy trên VM, mỗi 10 s chép bộ ảnh mới nhất trong `output/anh/lan_*` thành `~/phyrc_live/latest_{rgb,depth,depth_valid}.png`, giữ 40 ảnh RGB trong `history/`, và viết `status.md` (log đang ghi, thời gian mô phỏng, mốc `[STEP3]`/`S3_*`/lỗi, 5 dòng cuối). Chỉ đọc `output/`.
  - `participant/tools/live_view/pull_live.ps1` (mới): chạy trên Windows, `scp` thư mục `~/phyrc_live` về `C:\PhyRC_live` theo chu kỳ, dùng host trong `~/.ssh/config` của VS Code Remote-SSH.
  - `participant/tools/live_view/README.md` (mới): luồng dữ liệu và cách dùng.
  - `CLAUDE.md`: thêm mục “Bắt đầu phiên Claude Code trên VM” (đọc mục Đang làm và nhật ký trước, kiểm tra git, đối chiếu hash 5 file runtime, đường dẫn VM, cách xem ảnh, quy trình ghi nhật ký/PR).
  - `README.md`: thêm mục “Đang làm” và lệnh chạy v16 trên VM trong tmux (lấy từ README lịch sử v16, đổi `--policy` sang `/project/participant/step3_v16/...`).
- **Lệnh/thử nghiệm:** `bash -n vm_live_watch.sh`; chạy `ONCE=1` với thư mục `output/` giả (2 bộ PNG 1×1, 1 log có `[STEP3]`, `[RGBD] {"t": 12.05}`, `S3_ROLL_COMPLETE`) trong container cloud.
- **Kết quả:** Tạo đúng `latest_*.png`, `history/lan_1202_220000_t0012.0_rgb.png`, `status.md` có t = 12.05 s và các mốc. Chưa có lượt VM nào trong mục này.
- **Kiểm tra:** Chưa chạy `vm_live_watch.sh` trên VM thật, chưa chạy `pull_live.ps1` trên Windows. Chưa chạy v16 trên VM.
- **Git:** Branch `claude/project-thread-p9ztrx` tạo từ `main` tại `9ed19cf`. Commit, push và PR: xem lịch sử Git và PR tương ứng.
- **Ghi chú/việc tiếp theo:** Cần tên host SSH trong `~/.ssh/config` mà VS Code dùng và xác nhận SSH đăng nhập bằng key. Sau đó chạy v16 seed 0 kèm watcher. V16 chưa có pha nâng/giữ; pha này dự kiến làm ở v17.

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
