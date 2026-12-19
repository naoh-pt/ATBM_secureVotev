import argparse
import getpass
import ipaddress
import ssl
import sys
import warnings

import uvicorn

from .account_setup import (
    activate_new_account, activation_details, credential_file, credentials_path, prepare_accounts, rotate_account_passwords,
)
from .app import create_app
from .common import ApiError, audit, email_address, identifier
from .crypto import hash_password
from .enrollment import activate_device_with_code
from .identity_emails import lookup_email_key
from .storage import Storage


def new_password(email: str) -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        password = getpass.getpass(f"Mật khẩu mới cho {email}: ")
        confirmation = getpass.getpass("Nhập lại mật khẩu: ")
    if password != confirmation or not 12 <= len(password) <= 128 or len(password.encode()) > 256:
        raise ValueError("Hai mật khẩu cần khớp, từ 12 đến 128 ký tự và không quá 256 byte UTF-8.")
    return hash_password(password)


def bootstrap_admin(storage, email: str, name: str):
    email = email_address(email)
    email_key = lookup_email_key(storage, email)
    with storage.identity() as connection:
        existing = connection.execute("SELECT role FROM users WHERE email_key=?", (email_key,)).fetchone()
    if existing:
        if existing["role"] != "admin":
            raise ValueError(f"Tài khoản {email} đang có vai trò khác.")
        print(f"Tài khoản {email} đã tồn tại.")
        return
    password_hash = new_password(email)
    path = credentials_path(storage).with_name(f"ma-kich-hoat-{identifier()}.json")
    with credential_file(storage, path) as write, storage.identity(write=True) as connection:
        if connection.execute("SELECT 1 FROM users WHERE email_key=?", (email_key,)).fetchone():
            raise ValueError("Địa chỉ đã được đăng ký trong lúc chuẩn bị tài khoản.")
        user_id, code = activate_new_account(storage, connection, email, "admin", password_hash,
                                             {"full_name": name}, None, "operator")
        write(activation_details(connection, user_id, email, code))
    print(f"Tệp mã kích hoạt: {path}")


def recover_account(storage, args):
    email = email_address(args.email)
    reason = args.reason.strip()
    if not reason or len(reason) > 2000:
        raise ValueError("Cần ghi lý do khôi phục sau khi đã xác minh danh tính.")
    password_hash = new_password(email) if args.reset_password else None
    email_key = lookup_email_key(storage, email)
    path = credentials_path(storage).with_name(f"ma-kich-hoat-{identifier()}.json")
    with credential_file(storage, path) as write, storage.identity(write=True) as connection:
        user = connection.execute("SELECT id,status FROM users WHERE email_key=?", (email_key,)).fetchone()
        if user is None or user["status"] != "active":
            raise ValueError("Tài khoản cần tồn tại và đã được xác minh.")
        if password_hash is not None:
            connection.execute("UPDATE users SET password_hash=? WHERE id=?", (password_hash, user["id"]))
        code = activate_device_with_code(storage, connection, user["id"])
        audit(connection, "operator", "device.recovery_authorized", user["id"], reason)
        write(activation_details(connection, user["id"], email, code))
    print(f"Tệp mã kích hoạt: {path}")


def serve(storage, args):
    host = args.host
    loopback = host == "localhost"
    if not loopback:
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            pass
    if bool(args.tls_cert) != bool(args.tls_key) or (not loopback and not args.tls_cert):
        raise ValueError("Máy chủ ngoài loopback yêu cầu đồng thời --tls-cert và --tls-key.")
    if args.demo_console:
        if not loopback:
            raise ValueError("Trang quản trị demo chỉ chạy trên địa chỉ loopback.")
        scheme = "https" if args.tls_cert else "http"
        url_host = f"[{host}]" if ":" in host else host
        print(f"Trang quản trị demo: {scheme}://{url_host}:{args.port}/operator", flush=True)
    uvicorn.run(
        create_app(storage, demo_console=args.demo_console), host=host, port=args.port,
        ssl_certfile=args.tls_cert, ssl_keyfile=args.tls_key,
        ssl_version=ssl.PROTOCOL_TLS_SERVER, access_log=False,
        server_header=False, proxy_headers=False,
    )


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Quản trị máy chủ Hòm phiếu.")
    commands = parser.add_subparsers(dest="command", required=True)
    server = commands.add_parser("serve")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", default=8001, type=int)
    server.add_argument("--tls-cert")
    server.add_argument("--tls-key")
    server.add_argument("--demo-console", action="store_true", help="Mở trang quản trị demo trên máy chạy backend.")
    accounts = commands.add_parser("prepare-accounts", help="Thiết lập tài khoản cho đợt Bầu đại diện thành viên.")
    accounts.add_argument("--duration-hours", type=int, default=168, help="Thời gian nhận phiếu khi tạo đợt bầu mới.")
    rotation = commands.add_parser("rotate-account-passwords", help="Đổi mật khẩu cho bộ tài khoản chạy thử.")
    rotation.add_argument("--reissue-activation-codes", action="store_true",
                          help="Cấp mã ngắn mới cho toàn bộ bộ tài khoản thử và thu hồi thiết bị cũ.")
    account = commands.add_parser("create-admin")
    account.add_argument("--email", required=True)
    account.add_argument("--name", required=True)
    recovery = commands.add_parser("recover-account")
    recovery.add_argument("--email", required=True)
    recovery.add_argument("--reason", required=True)
    recovery.add_argument("--reset-password", action="store_true")
    args = parser.parse_args()
    storage = Storage.from_env()
    try:
        if args.command == "serve":
            serve(storage, args)
            return
        storage.initialize()
        if args.command == "prepare-accounts":
            path = prepare_accounts(storage, args.duration_hours)
            print(f"Tệp thông tin đăng nhập: {path}")
        elif args.command == "rotate-account-passwords":
            path = rotate_account_passwords(storage, reissue_activation_codes=args.reissue_activation_codes)
            print(f"Tệp thông tin đăng nhập đã cập nhật: {path}")
        elif args.command == "create-admin":
            bootstrap_admin(storage, args.email, args.name)
        else:
            recover_account(storage, args)
    except (ApiError, ValueError, getpass.GetPassWarning) as error:
        parser.exit(2, f"{getattr(error, 'message', str(error))}\n")
    except OSError:
        parser.exit(2, "Chưa thể đọc hoặc ghi dữ liệu cục bộ của Hòm phiếu. Kiểm tra thư mục dữ liệu.\n")


if __name__ == "__main__":
    main()
