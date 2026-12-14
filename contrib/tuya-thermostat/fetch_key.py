"""Read a Tuya device's local key by logging in with the app's QR code.

The same login Home Assistant uses: no developer account, the app account is
enough, and membership of the home will do. Tuya's cloud is asked once; the
session is closed before the script ends.

    python fetch_key.py USER_CODE              list the devices of the account
    python fetch_key.py USER_CODE DEVICE_ID    that device's key and datapoints

USER_CODE is shown in the app under Me > Settings > Account and Security.

With MYAGENT_URL (and MYAGENT_API_KEY when the server asks for one) the key is
written to the thermostat tool's settings instead of being printed.

Needs: pip install tuya-device-sharing-sdk cryptography qrcode
"""
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request

import qrcode
import qrcode.image.svg
from tuya_sharing import LoginControl, Manager

# The client the SDK was published for: Tuya issues no other for this login.
CLIENT_ID = "HA_3y9q4ak7g4ephrvke"
SCHEMA = "haauthorize"
QR_PREFIX = "tuyaSmart--qrLogin?token="
LOGIN_WAIT = 180
POLL_EVERY = 2
TOOL_ID = "thermostat"


def show_qr(token):
    code = qrcode.QRCode(border=2)
    code.add_data(QR_PREFIX + token)
    # tty=True fixes the colours, so the code scans on a light terminal too.
    code.print_ascii(tty=sys.stdout.isatty(), invert=True)
    # A terminal with wide line spacing draws a code no phone reads.
    path = os.path.join(tempfile.mkdtemp(prefix="tuya-qr-"), "qr.svg")
    code.make_image(image_factory=qrcode.image.svg.SvgPathFillImage).save(path)
    print(f"Scan it with the Tuya Smart or Smart Life app (the scan icon on the home page).\n"
          f"If the phone does not read it, open {path} in a browser.")


def login(user_code):
    control = LoginControl()
    answer = control.qr_code(CLIENT_ID, SCHEMA, user_code)
    if not answer.get("success"):
        sys.exit(f"Tuya refused the user code: {answer.get('msg')}")
    token = answer["result"]["qrcode"]
    show_qr(token)
    deadline = time.monotonic() + LOGIN_WAIT
    while time.monotonic() < deadline:
        time.sleep(POLL_EVERY)
        done, info = control.login_result(token, CLIENT_ID, user_code)
        if done:
            return info
    sys.exit("No scan within three minutes.")


def save_key(url, device_id, local_key):
    request = urllib.request.Request(
        f"{url.rstrip('/')}/api/tools/{TOOL_ID}/config",
        data=json.dumps({"device_id": device_id, "local_key": local_key}).encode(),
        headers={"Content-Type": "application/json"}, method="PUT")
    api_key = os.environ.get("MYAGENT_API_KEY")
    if api_key:
        request.add_header("Authorization", f"Bearer {api_key}")
    try:
        urllib.request.urlopen(request, timeout=20).close()
    except urllib.error.HTTPError as error:
        sys.exit(f"MyAgent refused the key: HTTP {error.code}")
    except OSError as error:
        sys.exit(f"MyAgent unreachable at {url}: {error}")


def main():
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    user_code = sys.argv[1]
    device_id = sys.argv[2] if len(sys.argv) == 3 else None
    info = login(user_code)
    manager = Manager(CLIENT_ID, user_code, info["terminal_id"], info["endpoint"],
                      {key: info[key] for key in
                       ("t", "uid", "expire_time", "access_token", "refresh_token")})
    try:
        manager.update_device_cache()
    finally:
        manager.unload()
    devices = manager.device_map
    if device_id is None:
        print(f"\n{len(devices)} devices:")
        for device in devices.values():
            print(f"  {device.id}  {device.name}  ({device.category})")
        return
    device = devices.get(device_id)
    if device is None:
        sys.exit(f"The account does not see device {device_id}.")
    print(f"\n{device.name} ({device.product_name})")
    for number, point in sorted(device.local_strategy.items()):
        code = point["status_code"]
        print(f"  dp {number}  {code} = {json.dumps(device.status.get(code))}"
              f"  {point['config_item']['valueDesc']}")
    url = os.environ.get("MYAGENT_URL")
    if url:
        save_key(url, device.id, device.local_key)
        print(f"Local key saved in the '{TOOL_ID}' tool settings.")
    else:
        print(f"local key: {device.local_key}")


if __name__ == "__main__":
    main()
