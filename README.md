# Hòm phiếu V2

Hòm phiếu V2 gồm ứng dụng Android cho cử tri, máy chủ FastAPI và web điều hành. V2 dùng dữ liệu riêng và có thể cài song song với V1 nhờ mã ứng dụng `vn.securevote.v2`. Máy chủ V2 mặc định dùng cổng `8001`.

- Ban bầu cử duyệt tài khoản, cấp mã kích hoạt thiết bị và xét quyền bầu theo từng cuộc bầu.
- Cử tri có thể xin mã mới từ điện thoại thay thế. Quản trị viên xử lý tại **Yêu cầu hỗ trợ** và giao mã qua kênh đã xác minh.
- Ứng dụng mã hóa lựa chọn trước khi gửi. Máy chủ ghi trạng thái đã bỏ phiếu và lưu bản mã riêng trong hòm phiếu trong cùng giao dịch.
- Khi đóng cuộc bầu, quản trị viên kiểm phiếu và công bố tổng số phiếu, số phiếu trắng, số phiếu không hợp lệ và kết quả từng ứng viên.

## Bắt đầu

```sh
git clone https://github.com/naoh-pt/ATBM_secureVotev.git
cd ATBM_secureVotev
```

[Hướng dẫn chạy từ bản clone](docs/HUONG_DAN_CHAY_THU.md) có lệnh cài phụ thuộc Python, tạo bộ dữ liệu demo, chạy web quản trị và build ứng dụng cho máy ảo Android hoặc điện thoại qua USB. Backend và web có thể chạy riêng khi chưa cài Android Studio.

## Cấu trúc

| Thư mục | Nội dung |
| --- | --- |
| `app/` | Ứng dụng Android |
| `backend/` | FastAPI, SQLite, dữ liệu mẫu và bài kiểm thử backend |
| `backend/operator_web/` | Web quản trị do FastAPI phục vụ tại `/operator` |
| `docs/` | [Hướng dẫn chạy](docs/HUONG_DAN_CHAY_THU.md), [quy trình nghiệp vụ](docs/NGHIEP_VU.md) và [thiết kế bảo mật](docs/BAO_MAT.md) |

Lệnh `prepare-accounts` tạo tài khoản, mật khẩu và mã kích hoạt demo riêng trên từng bản clone. Các tệp SQLite, khóa và thông tin đăng nhập được sinh trong `backend/data/`, thư mục được Git bỏ qua.
