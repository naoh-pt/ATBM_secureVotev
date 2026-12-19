# Quy trình Hòm phiếu V2

## Kiểu lá phiếu

| Kiểu | Cách chọn | Kết quả |
| --- | --- | --- |
| Bầu một người | Chọn một ứng viên hoặc gửi phiếu trắng | Số phiếu từng ứng viên |
| Bầu một ban | Chọn tối đa số ghế đã công bố, chẳng hạn chọn tối đa 3 người cho ban 3 ghế | Xếp theo số phiếu. Các ứng viên có phiếu cao nhất được xếp vào số ghế còn lại |
| Bầu theo vị trí | Chọn tối đa một người cho mỗi vị trí. Có thể bỏ trống từng mục | Kiểm phiếu và xác định người trúng cử riêng theo từng vị trí |
| Biểu quyết và lấy ý kiến | Chọn một phương án trong câu hỏi. Mẫu có Tán thành, Không tán thành và Không ý kiến. Quản trị có thể thay bằng các phương án riêng | Số phiếu và tỷ lệ mỗi phương án trên các phiếu hợp lệ có lựa chọn. Phiếu trắng được đếm riêng |
| Bỏ phiếu tín nhiệm | Chọn Tín nhiệm cao, Tín nhiệm hoặc Tín nhiệm thấp cho nội dung ghi trong tên đợt bầu | Phân bố ba mức tín nhiệm trên các phiếu hợp lệ có lựa chọn |
| Bầu theo thứ tự ưu tiên | Xếp hạng ít nhất một ứng viên hoặc gửi phiếu trắng. Có thể để ứng viên ngoài danh sách ưu tiên | Kiểm phiếu từng vòng để bầu một người |

Mỗi ứng viên được tính tối đa một lượt chọn từ một phiếu. Phiếu trắng cả đợt vẫn được ghi nhận là phiếu hợp lệ. Báo cáo của từng vị trí ghi số phiếu hợp lệ bỏ trống mục đó. Khi có đồng phiếu ở ngưỡng trúng cử, hệ thống hiển thị các ứng viên và số ghế cần xử lý theo thể lệ. Ghế chưa có ứng viên nhận được phiếu phù hợp được ghi là ghế chưa có người trúng cử.

Trong bầu theo thứ tự ưu tiên, mỗi phiếu được tính cho ứng viên còn trong cuộc mà cử tri xếp cao nhất. Nếu chưa có ai đạt trên 50% số phiếu còn lựa chọn, ứng viên ít phiếu nhất bị loại và phiếu được chuyển theo thứ tự đã ghi. Hệ thống báo riêng phiếu hết lựa chọn. Khi nhiều ứng viên đồng hạng thấp nhất ở bước loại, hệ thống dừng và hiển thị các ứng viên cần xử lý theo thể lệ. [Tham khảo cơ chế kiểm phiếu theo vòng](https://legislature.maine.gov/legis/statutes/21-A/title21-Asec723-A.html)

Trong biểu quyết, **Không ý kiến** là một lựa chọn được tính vào tỷ lệ. Tỷ lệ và số phiếu là kết quả tổng hợp để ban tổ chức đối chiếu với thể lệ thông qua đề xuất.

Trên Android, lá phiếu hiển thị giới hạn và số ứng viên đã chọn theo từng mục. Màn hình xem lại liệt kê ứng viên đã chọn và các mục bỏ trống. [Hướng dẫn giao diện lá phiếu VVSG 2.0](https://www.eac.gov/sites/default/files/document_library/files/Voluntary_Voting_System_Guidelines_Version_2_0.pdf#page=146)

## Quy trình cử tri và quản trị

| Bước | Cử tri | Ban bầu cử |
| --- | --- | --- |
| Duyệt tài khoản | Nhập số căn cước 12 chữ số và tải một ảnh căn cước. Ảnh chân dung là tùy chọn | Xem số, ảnh căn cước và thông tin hồ sơ trong **Duyệt đăng ký**, sau đó cấp mã cho thiết bị đầu tiên |
| Cấp quyền bầu | Mở chi tiết đợt bầu để xem trạng thái | Chọn cử tri lúc tạo đợt hoặc xét quyền trong **Quyền bỏ phiếu** |
| Gửi phiếu | Chọn ứng viên, phương án hoặc phiếu trắng, xem lại rồi xác nhận và xác thực sinh trắc học | Theo dõi số phiếu đã nhận và trạng thái đã sử dụng quyền bầu |
| Đổi điện thoại | Gửi yêu cầu từ máy mới và kích hoạt bằng mã thay thế | Xác minh danh tính, cấp mã và bàn giao qua kênh đã xác minh |
| Công bố | Xem kết quả trong chi tiết đợt bầu | Kiểm phiếu sau giờ đóng rồi công bố kết quả tổng hợp |

Khi tạo đợt bầu trên web, danh sách lấy từ bảng `users` trong cơ sở dữ liệu SQLite, lọc `role='voter'` và `status='active'`. **Chọn tất cả cử tri** áp dụng cho toàn bộ danh sách đã tải, kể cả khi đang tìm theo tên hoặc email. Khi lưu, hệ thống kiểm tra lại trạng thái tài khoản và ghi vào bảng `eligibility` của đợt bầu. Cử tri được duyệt sau đó có thể được bổ sung qua trang **Quyền bỏ phiếu**.

Khi số căn cước đã có trong hồ sơ chờ duyệt hoặc đã duyệt, hệ thống chặn yêu cầu tạo tài khoản và hiển thị thông báo chung cho người đăng ký. Trang **Duyệt đăng ký** hiển thị cảnh báo trùng và tài khoản đã giữ số đó. Hồ sơ từ phiên bản cũ có thể hiện trạng thái chưa có số và ảnh căn cước. Kiểm tra trùng áp dụng cho các số đã được lưu.

Một tài khoản có một quyền bầu trong mỗi đợt đủ điều kiện. Quyền được sử dụng khi hòm phiếu tiếp nhận thành công. Đổi thiết bị trước thời điểm đó cho phép cử tri chọn và gửi lại từ máy mới. Sau thời điểm đó, máy mới hiển thị trạng thái đã gửi và cuộc bầu vẫn giữ phiếu đã tiếp nhận.

Trên Android, nút **Đăng xuất** mở hộp thoại để xác nhận. Sau 5 phút không thao tác, app quay về màn hình đăng nhập kể cả khi cử tri đã chuyển sang ứng dụng khác. Khi mở lại, người dùng đăng nhập bằng thiết bị đã kích hoạt.

Khi gửi phiếu, app xác nhận ý định gửi rồi yêu cầu sinh trắc học để ký đúng lá phiếu đã mã hóa. Cử tri có thể hủy và quay lại sửa lựa chọn. Nếu mất kết nối sau khi bắt đầu gửi, dùng **Thử gửi lại** và xác thực lại để gửi phiếu đã lưu.

Biên nhận gồm tên và mã đợt bầu, mã biên nhận và trạng thái tiếp nhận. Sau khi gửi thành công, app lưu thêm giờ nhận phiếu theo giờ máy chủ và hiển thị theo GMT+7. Dùng mã biên nhận để kiểm tra hòm phiếu đã nhận phiếu hoặc làm mã tham chiếu khi báo sự cố. Tra cứu bằng mã chỉ xác nhận tiếp nhận. Kiểm chứng từng phiếu trong kết quả tổng hợp cần một cơ chế riêng.

Biên nhận đã lưu từ bản trước vẫn dùng được để tra cứu. Nếu máy mất kết nối đúng lúc gửi hoặc bị mất sau khi gửi, trạng thái quyền bầu trên tài khoản cho biết hòm phiếu đã nhận phiếu hay chưa.
