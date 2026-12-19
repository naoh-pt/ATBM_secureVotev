# Chạy Hòm phiếu V2 từ bản clone

## 1. Chuẩn bị

- Git và Python 3.10 trở lên. Mở PowerShell trên Windows hoặc Terminal trên macOS/Linux. Chạy các lệnh từ thư mục repo.
- Để build app, cài Android Studio hỗ trợ Android Gradle Plugin 8.13.2, JDK 17 hoặc JBR tương thích đi kèm Android Studio, Android SDK Platform 36, Build Tools 35.0.0 và Platform-Tools. Cài Android Emulator và ảnh hệ thống Android trong SDK Manager nếu dùng máy ảo. Android 9 (API 28) là phiên bản thấp nhất app hỗ trợ. [Yêu cầu của Android Gradle Plugin 8.13](https://developer.android.com/build/releases/agp-8-13-0-release-notes)
- Mở thư mục repo trong Android Studio, chọn **Sync Project with Gradle Files** và đợi tải phụ thuộc lần đầu. Android Studio sẽ ghi đường dẫn SDK vào `local.properties`. Khi build từ terminal chưa mở Android Studio, đặt `ANDROID_HOME` trỏ đến SDK. Nếu terminal không tìm thấy Java, đặt `JAVA_HOME` trỏ đến thư mục JDK hoặc `jbr` của Android Studio.

```sh
git clone https://github.com/naoh-pt/ATBM_secureVotev.git
cd ATBM_secureVotev
```

## 2. Chạy backend và web quản trị

Trên Windows, nếu lệnh `py` không có sẵn, thay `py -3` bằng `python`.

```powershell
py -3 -m venv .venv
$votePython = '.\.venv\Scripts\python.exe'
& $votePython -m pip install -r backend/requirements.txt
$env:VOTE_V2_DB_PATH = Join-Path (Get-Location) 'backend\data\demo\vote.sqlite3'
& $votePython -m backend prepare-accounts
& $votePython -m backend serve --host 127.0.0.1 --port 8001 --demo-console
```

Trên macOS hoặc Linux dùng các lệnh sau.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
export VOTE_V2_DB_PATH="$PWD/backend/data/demo/vote.sqlite3"
.venv/bin/python -m backend prepare-accounts
.venv/bin/python -m backend serve --host 127.0.0.1 --port 8001 --demo-console
```

1. Giữ cửa sổ backend mở. Vào [trang kiểm tra kết nối](http://127.0.0.1:8001/api/health) trên máy tính. Khi chạy thành công, phản hồi có `"status":"ok"`.
2. Mở `backend/data/demo/tai-khoan/danh-sach-tai-khoan.json`. Dùng mục có `"role": "admin"` để đăng nhập [web quản trị](http://127.0.0.1:8001/operator). Web cần `email` và `password`. App Android dùng thêm `activation_code` ở lần kích hoạt thiết bị đầu tiên.
3. Bộ demo có sẵn một đợt **Bầu đại diện thành viên** đang mở và 10 cử tri được cấp quyền. Mỗi bản clone tự sinh mật khẩu và mã riêng. Dữ liệu demo dùng để chạy trên máy cá nhân với tài khoản và thông tin minh họa.

### Chạy lại với dữ liệu hiện tại

Các lần sau, khai báo lại `VOTE_V2_DB_PATH` và chỉ chạy lệnh `serve` trong mục trên. Nếu đang dùng một tệp SQLite V2 khác, ví dụ `backend/data/vote.sqlite3`, gán biến này về đúng tệp đó. Mỗi bộ dữ liệu có tệp tài khoản ở thư mục `tai-khoan/` nằm cạnh tệp SQLite. Dừng backend bằng `Ctrl+C` trong cửa sổ đang chạy trước khi mở lại.

Nếu muốn làm lại demo hoặc cuộc bầu mẫu đã đóng, chọn thư mục mới cho `VOTE_V2_DB_PATH`, chẳng hạn `backend/data/demo-moi/vote.sqlite3`, rồi chạy `prepare-accounts` và `serve` với cùng đường dẫn. Nếu cần sao lưu một phiên V2, dừng backend và sao chép cùng lúc hai tệp SQLite và thư mục khóa nằm cạnh chúng.

## 3. Cài app Android

Mở một terminal riêng ở gốc repo. Trên Windows, khai báo đường dẫn ADB theo SDK đã cài.

```powershell
$sdk = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
$adb = Join-Path $sdk 'platform-tools\adb.exe'
& $adb devices -l
```

Trên macOS/Linux, thêm `platform-tools` của Android SDK vào `PATH` để chạy được `adb`. Các khối PowerShell bên dưới dùng `& $adb`. Trên macOS/Linux dùng `adb`, thay `.\gradlew.bat` bằng `./gradlew` và dùng dấu `/` trong đường dẫn.

### Máy ảo Android

Mở một thiết bị trong **Device Manager** của Android Studio, đợi Android khởi động rồi chạy.

```powershell
.\gradlew.bat :app:assembleDebug
& $adb -e install -r '.\app\build\outputs\apk\debug\app-debug.apk'
& $adb -e shell am start -n 'vn.securevote.v2/vn.securevote.MainActivity'
```

Bản này kết nối qua `http://10.0.2.2:8001`, địa chỉ dùng để truy cập máy tính từ Android Emulator. Nếu app báo mất kết nối, mở `http://10.0.2.2:8001/api/health` trong trình duyệt **máy ảo**. Kiểm tra backend còn chạy nếu trang này không mở được.

### Điện thoại thật qua USB

1. Bật **Tùy chọn nhà phát triển** và **Gỡ lỗi USB** trên điện thoại. Cắm cáp có truyền dữ liệu, mở khóa và chọn **Cho phép** khi điện thoại hỏi quyền gỡ lỗi. `adb devices -l` phải hiện thiết bị với trạng thái `device`.
2. Build và cài bản dành cho USB. Nếu vừa build bản máy ảo, lệnh build dưới đây sẽ tạo lại `app-debug.apk` với địa chỉ phù hợp cho điện thoại thật. Chỉ chạy lệnh cài sau khi build báo thành công.

```powershell
.\gradlew.bat :app:assembleDebug '-PsecureVoteDebugApiBaseUrl=http://127.0.0.1:8001'
& $adb -d install -r '.\app\build\outputs\apk\debug\app-debug.apk'
& $adb -d reverse tcp:8001 tcp:8001
& $adb -d shell am start -n 'vn.securevote.v2/vn.securevote.MainActivity'
```

Nếu đã cài bản USB, sau khi cắm lại cáp chỉ cần chạy lại hai lệnh cuối. Khi cắm nhiều điện thoại, thay `-d` bằng `-s MÃ_THIẾT_BỊ` lấy từ `devices -l`. Nếu mất kết nối, kiểm tra `adb -d reverse --list` rồi mở `http://127.0.0.1:8001/api/health` bằng trình duyệt **trên điện thoại**.

Mỗi máy build dùng khóa debug riêng. Nếu bản đã cài có chữ ký khác, Android sẽ từ chối cài đè. Với máy thử, có thể gỡ bản cũ rồi cài lại. Gỡ app làm mất phiên và biên nhận lưu trên thiết bị. Nếu tài khoản đã gắn với thiết bị, cần xin cấp lại mã kích hoạt sau khi cài lại.

### Kích hoạt và thử gửi phiếu

1. Cài khóa màn hình và đăng ký vân tay đủ mạnh trên điện thoại. Với máy ảo, cài PIN và đăng ký vân tay trong **Settings** của Android. Trong **Extended controls → Fingerprint**, gửi thao tác chạm để đăng ký và xác thực khi app yêu cầu.
2. Mở **Kích hoạt hoặc đổi máy → Nhập mã kích hoạt**. Dùng `email`, `password` và `activation_code` của tài khoản cử tri trong tệp JSON vừa tạo.
3. Vào **Bầu chọn**, mở **Bầu đại diện thành viên**, chọn ứng viên, xem lại và gửi phiếu. Xác thực vân tay theo yêu cầu của app. Sau khi gửi, xem biên nhận trên thiết bị.

## Kiểm tra luồng đổi thiết bị

1. Trên máy thứ nhất, mở **Kích hoạt hoặc đổi máy → Nhập mã kích hoạt**. Đăng nhập bằng tài khoản cử tri đã duyệt và thử mở phiếu trong một đợt đang nhận phiếu.
2. Trên máy thứ hai, mở **Kích hoạt hoặc đổi máy → Xin cấp lại mã**. Điền email, mật khẩu của cùng tài khoản và mô tả tình trạng máy cũ. Chọn **Gửi ban tổ chức**.
3. Trên web, mở **Yêu cầu hỗ trợ**, chọn yêu cầu và đặt trạng thái **Đang xử lý** khi cần thêm thời gian xác minh. Sau khi đối chiếu danh tính, ghi căn cứ, đánh dấu xác nhận và chọn **Cấp mã và hoàn tất yêu cầu**. Bàn giao mã qua kênh đã xác minh.
4. Kích hoạt máy thứ hai bằng mã vừa cấp. Tài khoản có thể gửi phiếu nếu quyền bầu chưa dùng. Nếu hòm phiếu đã tiếp nhận, chi tiết đợt bầu sẽ hiện **Phiếu đã được tiếp nhận**. Máy cũ cần xác minh thiết bị lại khi phiên bị thu hồi.
5. Trên web, mở **Quyền bỏ phiếu** để xem quyền từng tài khoản và trạng thái đã sử dụng. Trong **Cuộc bầu**, dùng **Kết thúc sớm** cho đợt thử rồi **Kiểm phiếu và công bố**. Mở **Kết quả** để đối chiếu tổng phiếu và số phiếu từng ứng viên.

## Thử các kiểu lá phiếu

Khởi động lại backend V2 với dữ liệu hiện tại rồi cài APK V2.7.0 trên Android. Sau khi nâng cấp, dùng bản này để gửi phiếu kèm xác thực sinh trắc học.

1. Trên web hoặc phần **Quản trị bầu chọn** của app, chọn **Cuộc bầu → Tạo đợt bầu**.
2. Chọn kiểu lá phiếu. Với **Biểu quyết và lấy ý kiến**, sửa các phương án mẫu theo câu hỏi. Với **Bỏ phiếu tín nhiệm**, nhập đối tượng cần đánh giá vào tên đợt bầu. Với **Bầu theo thứ tự ưu tiên**, thêm ứng viên và ghi thể lệ xử lý đồng phiếu vào mô tả đợt bầu.
3. Trên web, dùng **Chọn tất cả cử tri** hoặc đánh dấu từng người. Đặt giờ mở và đóng rồi lưu. Sau khi mở, dùng tài khoản cử tri để chọn phương án, mức tín nhiệm hoặc xếp hạng. Chọn **Xem lại lá phiếu → Xác nhận và gửi phiếu → Tiếp tục xác thực** rồi xác nhận sinh trắc học.
4. Khi kết thúc, chọn **Kiểm phiếu và công bố**. Các phiếu ý kiến hiện số lượng và tỷ lệ theo lựa chọn. Lá phiếu xếp hạng hiển thị từng vòng, ứng viên dừng xét, phiếu hết lựa chọn và tình trạng đồng phiếu nếu có.

## Kiểm tra xác nhận và hết phiên trên Android

1. Trong **Tài khoản**, chọn **Đăng xuất → Quay lại** để kiểm tra thao tác hủy. Mở lại hộp thoại và chọn **Đăng xuất** để về màn hình đăng nhập.
2. Đăng nhập và để app không thao tác trong 5 phút. App hiển thị thông báo phiên hết hạn. Có thể kiểm tra lại bằng cách đưa app xuống nền rồi mở lại sau thời gian này.
3. Mở một lá phiếu và đến bước **Tiếp tục xác thực**. Hủy cửa sổ sinh trắc học rồi mở lại lá phiếu để kiểm tra rằng quyền bầu vẫn còn. Quay lại xác nhận, xác thực và kiểm tra biên nhận.

## Kiểm thử backend và Android

Chạy từ gốc repo. Trên macOS/Linux, dùng `.venv/bin/python` và `./gradlew`.

```powershell
& .\.venv\Scripts\python.exe -m unittest discover -s backend/tests -v
.\gradlew.bat :app:lintDebug
```

## Thử đăng ký với ảnh minh họa

Trong bộ dữ liệu thử, chọn **Đăng ký tài khoản**, nhập một số minh họa 12 chữ số và chọn một ảnh tĩnh ở mục **Ảnh căn cước**. Có thể bỏ qua ảnh chân dung. Trên web, mở **Duyệt đăng ký** để xem số và phóng to ảnh. Gửi lại đăng ký với email khác và cùng số minh họa để kiểm tra thông báo chung trên app và cảnh báo trùng trên web. Hệ thống kiểm tra định dạng ảnh và số trùng trong dữ liệu. Ban bầu cử đối chiếu danh tính khi duyệt hồ sơ.
