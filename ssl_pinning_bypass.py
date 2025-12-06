import lzma
import os
import subprocess
import sys
import time
import threading
import art
import frida
import requests
from termcolor import colored


def get_device_arch() -> str:
    """Lấy kiến trúc CPU của thiết bị Android."""
    try:
        result = subprocess.run(
            ["adb", "shell", "getprop", "ro.product.cpu.abi"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        arch = result.stdout.strip()
        arch_map = {
            "arm64-v8a": "android-arm64",
            "armeabi-v7a": "android-arm",
            "x86": "android-x86",
            "x86_64": "android-x86_64",
        }
        print(
            colored(f"[✔] Kiến trúc thiết bị: {arch}", "light_green", attrs=["bold"]))
        return arch_map.get(arch, arch)
    except subprocess.TimeoutExpired:
        print(
            colored(
                "[-] Lỗi: Timeout khi lấy kiến trúc thiết bị. ADB có đang kết nối không?",
                "light_red",
                attrs=["bold"],
            )
        )
        sys.exit(1)
    except subprocess.CalledProcessError:
        print(
            colored(
                "[-] Lỗi: Không thể lấy kiến trúc thiết bị. ADB có đang kết nối không?",
                "light_red",
                attrs=["bold"],
            )
        )
        sys.exit(1)


def check_adb_availability() -> bool:
    """Kiểm tra xem Android Debug Bridge (ADB) có sẵn trên hệ thống không."""
    try:
        subprocess.run(["adb", "version"], capture_output=True,
                       text=True, timeout=5)
        return True
    except FileNotFoundError:
        print(colored(
            "[-] Không tìm thấy ADB. Vui lòng cài đặt ADB và thêm vào PATH.", "light_red", attrs=["bold"]))
        sys.exit(1)
    except subprocess.TimeoutExpired:
        print(colored("[-] Timeout khi kiểm tra ADB.",
              "light_red", attrs=["bold"]))
        sys.exit(1)


def check_root_access() -> bool:
    """Kiểm tra xem thiết bị có quyền root không."""
    try:
        result = subprocess.run(
            ["adb", "shell", "su", "-c", "id"], capture_output=True, text=True, timeout=5)
        if "uid=0" in result.stdout or result.returncode == 0:
            return True
        result = subprocess.run(
            ["adb", "shell", "su", "-c", "test -w /data/local/tmp"], capture_output=True, text=True, timeout=5)
        return result.returncode == 0
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError, Exception):
        return False


def check_device_connection() -> None:
    """Kiểm tra xem có thiết bị Android nào được kết nối không."""
    try:
        result = subprocess.run(["adb", "get-state"],
                                capture_output=True, text=True, timeout=5)
        if "device" not in result.stdout:
            print(colored(
                "[-] Lỗi: Không có thiết bị được kết nối. Vui lòng kết nối thiết bị Android.", "light_red", attrs=["bold"]))
            sys.exit(1)
        manufacturer = _get_prop("ro.product.manufacturer").title()
        device_name = _get_prop("ro.product.device").title()
        android_version = _get_prop("ro.build.version.release")
        print(colored(
            f"[✔] Đã phát hiện và kết nối thiết bị {manufacturer} {device_name} với Android {android_version}", "light_green", attrs=["bold"]))

        print(colored("[*] Đang kiểm tra quyền root...",
              "light_grey", attrs=["bold"]))
        if check_root_access():
            print(colored("[✔] Thiết bị đã có quyền root!",
                  "light_green", attrs=["bold"]))
        else:
            print(colored(
                "[!] Cảnh báo: Thiết bị có thể chưa có quyền root hoặc su không hoạt động đúng.", "light_yellow", attrs=["bold"]))
            print(colored(
                "[!] Frida server cần quyền root để chạy. Script sẽ tiếp tục nhưng có thể gặp lỗi.", "light_yellow", attrs=["bold"]))
    except subprocess.TimeoutExpired:
        print(
            colored(
                "[-] Lỗi: Timeout khi kiểm tra kết nối thiết bị.",
                "light_red",
                attrs=["bold"],
            )
        )
        sys.exit(1)
    except Exception as e:
        print(
            colored(
                f"[-] Lỗi khi kiểm tra kết nối thiết bị: {e}",
                "light_red",
                attrs=["bold"],
            )
        )
        sys.exit(1)


def check_existing_frida_server() -> bool:
    """Kiểm tra xem frida-server đã tồn tại trên thiết bị chưa."""
    try:
        result = subprocess.run(
            ["adb", "shell", "ls", "/data/local/tmp/frida-server"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            print(
                colored(
                    "[*] Frida server đã tồn tại trên thiết bị, đang khởi động server...",
                    "light_grey",
                    attrs=["bold"],
                )
            )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, Exception):
        return False


def _run_hook_in_thread(filename=None) -> None:
    """Chạy hook trong thread riêng sau khi frida-server đã sẵn sàng."""
    try:
        # Đợi 5 giây để frida-server khởi động hoàn toàn
        time.sleep(5)
        # In thông báo sau khi đợi
        print(
            colored(
                "[✔] Frida server đã chạy! Bạn có thể sử dụng Frida để inject",
                "light_green",
                attrs=["bold"],
            )
        )
        # Gọi hook_proxygen_SSLVerification() sau khi frida-server đã sẵn sàng
        hook_proxygen_SSLVerification()
    except subprocess.CalledProcessError as e:
        print(colored(f"[-] Lỗi: {e}", "light_red", attrs=["bold"]))
        sys.exit(1)
    except Exception as e:
        print(
            colored(f"[-] Lỗi trong thread: {e}", "light_red", attrs=["bold"]))
        sys.exit(1)


def start_frida(filename=None) -> None:
    """Khởi động Frida server trên thiết bị. Nếu có filename, sẽ push file lên trước."""
    try:
        # Dừng frida-server hiện có (nếu có)
        print(
            colored(
                "[*] Đang dừng frida-server hiện có (nếu có)...",
                "light_grey",
                attrs=["bold"],
            )
        )
        subprocess.run(
            ["adb", "shell", 'su -c "pkill -9 frida-server"'],
            capture_output=True,
            shell=True,
            timeout=5,
        )
        time.sleep(1)

        # Đẩy file lên thiết bị nếu có
        if filename:
            print(
                colored(
                    "[*] Đang đẩy frida-server lên thiết bị...",
                    "light_grey",
                    attrs=["bold"],
                )
            )
            result = subprocess.run(
                ["adb", "push", filename, "/data/local/tmp/frida-server"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            output = result.stdout + result.stderr
            if "pushed" in output.lower() or result.returncode == 0:
                print(colored(
                    "[+] Đã đẩy frida-server lên thiết bị thành công", "light_green", attrs=["bold"]))
            else:
                print(colored(
                    f"[!] Cảnh báo: Có thể push không thành công: {output}", "light_yellow", attrs=["bold"]))

        print(colored("[*] Đang thiết lập quyền thực thi...",
              "light_grey", attrs=["bold"]))
        subprocess.run(
            ["adb", "shell", 'su -c "chmod 755 /data/local/tmp/frida-server"'],
            capture_output=True,
            shell=True,
            timeout=5,
        )

        # Tạo thread để chạy hook sau khi frida-server đã sẵn sàng
        frida_thread = threading.Thread(
            target=_run_hook_in_thread, args=(filename,), daemon=False
        )
        frida_thread.start()
        # Đợi thread khởi động
        time.sleep(1)

        # Chạy frida-server (sẽ block process này)
        print(colored("[*] Đang khởi động frida-server...",
              "light_grey", attrs=["bold"]))
        subprocess.run(
            ["adb", "shell", 'su -c "/data/local/tmp/frida-server -D"'],
            capture_output=True,
            shell=True,
        )

    except subprocess.TimeoutExpired:
        print(
            colored(
                "[-] Lỗi: Timeout khi thực thi lệnh ADB",
                "light_red",
                attrs=["bold"],
            )
        )
        sys.exit(1)
    except subprocess.CalledProcessError as e:
        print(
            colored(
                f"[-] Lỗi khi thực thi lệnh: {e}",
                "light_red",
                attrs=["bold"],
            )
        )
        sys.exit(1)
    except Exception as e:
        print(
            colored(
                f"[-] Lỗi không mong đợi: {e}",
                "light_red",
                attrs=["bold"],
            )
        )
        sys.exit(1)


def download_frida_server(frida_version, arch) -> str:
    """Tải xuống Frida server cho kiến trúc được chỉ định."""
    base_url = f"https://github.com/frida/frida/releases/download/{frida_version}"
    filename = f"frida-server-{frida_version}-{arch}"
    url = f"{base_url}/{filename}.xz"

    print(colored(
        f"[*] Đang tải xuống Frida server từ: {url}", "light_grey", attrs=["bold"]))

    try:
        response = requests.get(url, timeout=60)
        response.raise_for_status()
        print(colored("[✔] Tải xuống thành công, đang giải nén...",
              "light_green", attrs=["bold"]))

        with open(f"{filename}.xz", "wb") as f:
            f.write(response.content)

        with lzma.open(f"{filename}.xz", "rb") as compressed:
            with open("frida-server", "wb") as decompressed:
                decompressed.write(compressed.read())

        os.remove(f"{filename}.xz")
        if os.path.exists(filename):
            os.remove(filename)

        return "frida-server"
    except requests.exceptions.RequestException as e:
        print(colored(
            f"[-] Lỗi khi tải xuống Frida server: {e}", "light_red", attrs=["bold"]))
        sys.exit(1)
    except Exception as e:
        print(colored(
            f"[-] Lỗi không mong đợi khi tải xuống Frida server: {e}", "light_red", attrs=["bold"]))
        sys.exit(1)


def _get_prop(prop_name) -> str:
    """Lấy giá trị của một system property từ thiết bị Android bằng ADB."""
    try:
        result = subprocess.check_output(
            ["adb", "shell", "getprop", prop_name], timeout=5)
        return result.decode("utf-8").strip()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return "Unknown"


def _validate_js_file(script_path: str) -> bool:
    """Kiểm tra xem file JavaScript có tồn tại không."""
    if not os.path.exists(script_path):
        print(colored(
            f"[-] Không tìm thấy file JavaScript: {script_path}", "light_red", attrs=["bold"]))
        return False
    return True


def _load_js_code(script_path: str) -> str:
    """Đọc mã JavaScript từ một file."""
    try:
        if _validate_js_file(script_path):
            with open(script_path, "r", encoding="utf-8") as f:
                return f.read()
        else:
            sys.exit(1)
    except Exception as e:
        print(
            colored(f"[-] Không thể đọc file JS: {e}", "light_red", attrs=["bold"]))
        sys.exit(1)


def start_frida_server() -> None:
    """Thiết lập và khởi động Frida server trên thiết bị."""
    print(colored("[*] Đang bắt đầu thiết lập Frida server...",
          "light_grey", attrs=["bold"]))

    check_adb_availability()
    check_device_connection()
    device_arch = get_device_arch()
    print(colored("[*] Đang sử dụng Frida phiên bản: 16.5.9",
          "light_grey", attrs=["bold"]))

    if check_existing_frida_server():
        start_frida()
    else:
        filename = download_frida_server("16.5.9", device_arch)
        start_frida(filename=filename)
        # Dọn dẹp file đã tải xuống
        if os.path.exists(filename):
            os.remove(filename)


def hook_proxygen_SSLVerification() -> None:
    """Hook SSL verification trong ứng dụng Facebook bằng Frida."""
    script_path = "./ssl_pinning_bypass.js"
    js_code = _load_js_code(script_path)

    try:
        # Kết nối đến thiết bị USB
        device = frida.get_usb_device(timeout=5)
        print(colored(
            "[*] Đang spawn ứng dụng com.facebook.katana...", "light_grey", attrs=["bold"]))

        # Spawn và attach vào ứng dụng Facebook
        pid = device.spawn(["com.facebook.katana"])
        session = device.attach(pid)
        device.resume(pid)

        # Load script JavaScript
        script = session.create_script(js_code)

        # Định nghĩa message handler
        script.on("message", lambda message, data: print(
            colored(f"[Frida] {message}", "light_grey", attrs=["bold"])))
        script.load()

        print(
            colored(
                "[✔] Script đã được load và đang chạy. Nhấn Ctrl+C để dừng.",
                "light_green",
                attrs=["bold"],
            )
        )
        sys.stdin.read()
    except frida.TransportError:
        print(
            colored(
                "[-] Không thể kết nối đến thiết bị. Đảm bảo Frida server đang chạy.",
                "light_red",
                attrs=["bold"],
            )
        )
        sys.exit(1)
    except Exception as e:
        print(colored(f"[-] Lỗi: {e}", "light_red", attrs=["bold"]))
        sys.exit(1)


# -------------------- UI ---------------------


def create_logo():
    """Tạo và hiển thị logo của ứng dụng."""
    app_logo = art.text2art("\nCuaaPro", font="roman")
    print(colored("Chào mừng đến với dự án", "light_blue", attrs=["bold"]))
    print(colored(app_logo, "light_blue", attrs=["bold"]), end="")


if __name__ == "__main__":
    create_logo()
    start_frida_server()
