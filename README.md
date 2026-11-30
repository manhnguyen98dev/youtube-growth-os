# YouTube Growth OS AI

Ứng dụng desktop Windows 11, chạy cục bộ, quản lý nhiều kênh YouTube: nghiên cứu → sản xuất → **bạn duyệt đúng phiên bản** → đăng → theo dõi.

> **Trạng thái: Milestone 0 + 1** (nền tảng đa kênh + mô hình duyệt). Kết nối YouTube hiện là **MOCK**.
> Chưa có OAuth thật, chưa có nghiên cứu/AI/sản xuất. Xem [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).

## Yêu cầu
- Windows 11, PowerShell 5+
- Python 3.12+ (`py -3.12 --version`)
- Node.js 20+ (`node --version`)
- Rust stable + Microsoft C++ Build Tools + WebView2 (theo https://v2.tauri.app/start/prerequisites/) — chỉ cần cho cửa sổ desktop/installer
- (Tuỳ chọn) PostgreSQL 16 cho chế độ production

## Cài đặt (PowerShell, tại thư mục repo)
```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```
Script sẽ: tạo `.env` và `desktop\.env.local`, tạo `.venv`, cài thư viện, chạy migration, chạy test, nạp dữ liệu demo 2 kênh MOCK, `npm ci`.

Đổi `LOCAL_API_TOKEN` trong `.env` và `VITE_LOCAL_API_TOKEN` trong `desktop\.env.local` thành **cùng một** chuỗi ngẫu nhiên.

## Chạy
Cửa sổ PowerShell 1 (backend, giữ mở):
```powershell
powershell -ExecutionPolicy Bypass -File scripts\run-backend.ps1
```
Cửa sổ PowerShell 2 (desktop):
```powershell
powershell -ExecutionPolicy Bypass -File scripts\run-desktop.ps1
```
Không có Rust? Chạy giao diện trong trình duyệt: `cd desktop; npm run dev` rồi mở http://127.0.0.1:1420

API docs: http://127.0.0.1:8765/docs

## Thử luồng duyệt (demo)
1. **Portfolio**: thấy 2 kênh MOCK, mỗi kênh 1 gói chờ duyệt.
2. **Hàng chờ duyệt**: xem kênh đích, tiêu đề, mô tả, tags, lịch, cảnh báo QA, phiên bản + hash.
   Gõ 6 ký tự cuối ID kênh để bật nút **Duyệt**.
3. Vào kênh → **Tải lên riêng tư** → **Lên lịch theo bản đã duyệt** → trạng thái **Đã xác minh** (mock).
4. Thử sửa một gói đã duyệt (API `POST .../versions`) → trạng thái chuyển **Duyệt hết hiệu lực**, không thể tải lên.

## Test
```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest -q
# Chạy cùng bộ test trên PostgreSQL (CSDL sẽ bị XOÁ trước mỗi test — chỉ dùng CSDL test):
$env:TEST_DATABASE_URL="postgresql+psycopg://postgres:PASS@127.0.0.1:5432/growth_os_test"
..\.venv\Scripts\pip.exe install -r requirements-postgres.txt
..\.venv\Scripts\python.exe -m pytest -q
```
Kết quả thực tế lần gần nhất: [docs/test-results-m1.txt](docs/test-results-m1.txt) (40/40 trên SQLite và PostgreSQL 16).

## PostgreSQL (production)
```powershell
..\.venv\Scripts\pip.exe install -r backend\requirements-postgres.txt
# trong .env:
# DATABASE_URL=postgresql+psycopg://growth_os:MAT_KHAU@127.0.0.1:5432/growth_os
cd backend; ..\.venv\Scripts\python.exe -m app.migrate
```

## Sao lưu / khôi phục (SQLite)
Dừng backend, rồi `scripts\backup-sqlite.ps1`. Khôi phục: dừng backend, chép file backup đè lên `backend\data\growth_os.db`.
PostgreSQL: `pg_dump -Fc growth_os > growth_os.dump` / `pg_restore -d growth_os growth_os.dump`.

## Đóng gói installer
`scripts\build-installer.ps1` → `desktop\src-tauri\target\release\bundle\` (.msi và .exe). *Chưa được build thử trên Windows.*
Bản hiện tại chưa nhúng backend vào installer (Milestone 8): vẫn cần chạy backend riêng.

## Xử lý sự cố
| Triệu chứng | Cách xử lý |
|---|---|
| UI báo “Không kết nối được backend” | Backend chưa chạy hoặc sai `VITE_API_BASE` |
| Lỗi 401 khi bấm nút | `LOCAL_API_TOKEN` (.env) khác `VITE_LOCAL_API_TOKEN` (desktop\.env.local) |
| `no such table` | Chạy `python -m app.migrate` trong `backend` |
| Port 1420 / 8765 bận | Tắt tiến trình đang chiếm port (`Get-NetTCPConnection -LocalPort 8765`) |
| `npm run tauri dev` lỗi link/MSVC | Cài “Desktop development with C++” trong Visual Studio Build Tools |
| Log | `backend\logs\growth_os.log` (JSON, khoá bí mật đã được che) |

## Tài liệu
- [docs/GAP_ANALYSIS.md](docs/GAP_ANALYSIS.md) — đối chiếu từng yêu cầu của spec
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — sơ đồ kiến trúc & cổng duyệt
- [docs/API.md](docs/API.md) — danh sách endpoint
- [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md) — đã làm, giới hạn, bước tiếp theo
