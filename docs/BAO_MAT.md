# Thiết kế bảo mật V2

## Tiếp nhận và kiểm phiếu

Ứng dụng mã hóa nội dung có độ dài cố định bằng AES-256-GCM và khóa ngẫu nhiên cho từng phiếu. RSA-OAEP 3072 bit với SHA-256 bọc khóa AES. Mã cuộc bầu và phiên bản lá phiếu gắn với dữ liệu xác thực của bản mã. Kiểu bầu một người giữ định dạng bản rõ 192 byte. Hai kiểu nhiều lựa chọn dùng bản rõ 1.536 byte chứa danh sách mã ứng viên. Độ dài bản mã được giữ cố định theo định dạng trên mỗi đợt bầu. Khi kiểm phiếu, hệ thống kiểm tra mã ứng viên, lựa chọn trùng và giới hạn theo từng vị trí. Hòm phiếu lưu mã đợt bầu, biên nhận ngẫu nhiên, khóa đã bọc, nonce và bản mã. Giờ nhận phiếu chỉ có trong phản hồi tiếp nhận gửi về app và được lưu trong kho mã hóa trên thiết bị đã gửi. Tra cứu biên nhận trả về tên và mã đợt bầu, mã biên nhận và trạng thái tiếp nhận. Giữ giờ chính xác trên thiết bị hạn chế việc đối chiếu thời gian gửi với các hoạt động đăng nhập. [EAC VVSG 2.0 về tính bí mật của lá phiếu](https://www.eac.gov/sites/default/files/document_library/files/Voluntary_Voting_System_Guidelines_Version_2_0.pdf#page=195)

Máy chủ xác minh phiên thiết bị còn hiệu lực, quyền bầu và hạn gửi ngay trong giao dịch tiếp nhận. Bảng `submissions` trong cơ sở dữ liệu tài khoản có khóa chính gồm mã đợt và mã cử tri. Hòm phiếu dùng tệp SQLite riêng và chỉ lưu các trường cần cho kiểm phiếu và tra biên nhận. Hai bảng được cập nhật cùng lúc qua `ATTACH DATABASE` với rollback journal, giúp tránh ghi hai phiếu hoặc đánh dấu đã gửi khi giao dịch lưu phiếu thất bại. [SQLite ATTACH DATABASE](https://www.sqlite.org/lang_attach.html)

Mỗi lần gửi hoặc gửi lại phiếu cần một thử thách có hiệu lực tối đa hai phút. Khóa thiết bị trong Android Keystore ký thử thách và mã băm của lá phiếu mã hóa sau khi cử tri xác thực sinh trắc học. Backend kiểm tra chữ ký, phiên thiết bị và mã đợt bầu rồi xóa thử thách trong giao dịch nhận phiếu. Hòm phiếu chỉ nhận các trường dùng cho kiểm phiếu và biên nhận. [Android BiometricPrompt.CryptoObject](https://developer.android.com/reference/android/hardware/biometrics/BiometricPrompt.CryptoObject)

API kiểm phiếu chỉ mở khóa bầu sau giờ đóng. Kết quả trả về gồm tổng phiếu, số phiếu hợp lệ, không hợp lệ, phiếu trắng và số phiếu từng ứng viên. Máy chủ giữ khóa giải mã cục bộ. Máy chủ đang nhận phiếu thấy phiên đã xác thực và bản mã trong cùng yêu cầu, nên mô hình bảo vệ tập trung vào dữ liệu được lưu và đòi hỏi tin cậy máy chủ lúc tiếp nhận. Giao diện quản trị làm việc với quyền cử tri và số liệu công bố. Trình chạy mặc định tắt access log.

## Kích hoạt và đổi thiết bị

Mã kích hoạt gồm 8 ký tự, dùng một lần trong 72 giờ và được lưu dưới dạng HMAC gắn với tài khoản. Thiết bị cần mật khẩu, mã còn hiệu lực và chữ ký thử thách từ khóa Android Keystore được mở bằng sinh trắc học để đăng ký. Phiên cũ, thử thách cũ, quyền đăng nhập bằng thiết bị cũ và mã chưa sử dụng trước đó bị thu hồi khi cấp lại. Ban bầu cử phải xác minh danh tính và ghi căn cứ trước khi cấp mã mới. Kết quả xử lý hiển thị trong mục tra cứu của cử tri. Quản trị viên chuyển mã riêng qua kênh đã xác minh. [NIST SP 800-63B về thay thế và khôi phục thiết bị xác thực](https://pages.nist.gov/800-63-4/sp800-63b.html)

Android theo dõi 5 phút không thao tác bằng đồng hồ đơn điệu của hệ thống. Khi hết hạn hoặc người dùng xác nhận đăng xuất, app đóng các màn hình của phiên, xóa token lưu cục bộ và gửi yêu cầu thu hồi. Thu hồi tức thời trên máy chủ cần có kết nối. Lần đăng nhập tiếp theo bằng thiết bị đó thu hồi các phiên cũ còn lại trên máy chủ.

## Hồ sơ căn cước

Số và ảnh căn cước được mã hóa trong bảng `voter_identity_documents` của cơ sở dữ liệu tài khoản. Hệ thống so trùng bằng HMAC theo ngữ cảnh riêng và ràng buộc duy nhất của SQLite. Tạo tài khoản và lưu căn cước diễn ra trong cùng giao dịch. Chỉ API quản trị được phép trả số và ảnh căn cước. Cảnh báo trùng ghi mã tài khoản cùng thời điểm, còn hòm phiếu lưu riêng theo thiết kế ở trên.

## Dữ liệu V1

V2 khởi tạo kho dữ liệu mới để tránh chuyển các quyền ẩn danh và phiếu theo giao thức V1 sang giao thức khác giữa cuộc bầu. Khi mở kho V1, V2 báo cần chọn `VOTE_V2_DB_PATH` khác.
