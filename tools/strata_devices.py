"""Query the same CUDA device ordinals that the Agent process would see."""
import ctypes
import json
import sys


def recommend(data):
    """Use the same visible-device and driver constraints as the 4.2.0 launcher."""
    cards = data.get("devices", [])
    driver = data.get("driver", 0)
    if not cards:
        return "", "no_device"
    if driver < 12000:
        return "", "driver"
    sms = {card["sm"] for card in cards}
    standard = all(75 <= sm < 110 or 120 <= sm < 130 for sm in sms)
    if standard and driver >= 13000:
        return "cu130", ""
    if all(60 <= sm < 90 for sm in sms):
        return "cu129", ""
    if standard:
        return "", "driver13"
    return "", "mixed" if len(sms) > 1 else "unsupported_device"


def inspect(*, include_uuid=False):
    if sys.platform == "linux":
        cuda = ctypes.CDLL("libcuda.so.1")
    else:
        cuda = ctypes.WinDLL("nvcuda.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32

    def call(function, *args):
        if function(*args) != 0:
            raise OSError("CUDA driver query failed")

    call(cuda.cuInit, 0)
    count, driver = ctypes.c_int(), ctypes.c_int()
    call(cuda.cuDriverGetVersion, ctypes.byref(driver))
    call(cuda.cuDeviceGetCount, ctypes.byref(count))
    devices = []
    for index in range(count.value):
        device, major, minor = ctypes.c_int(), ctypes.c_int(), ctypes.c_int()
        name = ctypes.create_string_buffer(256)
        call(cuda.cuDeviceGet, ctypes.byref(device), index)
        call(cuda.cuDeviceGetName, name, len(name), device)
        call(cuda.cuDeviceComputeCapability, ctypes.byref(major), ctypes.byref(minor), device)
        devices.append({"name": name.value.decode("utf-8", "replace"), "sm": 10 * major.value + minor.value})
        if include_uuid:
            from uuid import UUID
            uid = ctypes.create_string_buffer(16)
            call(cuda.cuDeviceGetUuid, uid, device)
            devices[-1]["uuid"] = "gpu-" + str(UUID(bytes=uid.raw))
    return {"driver":driver.value, "devices":devices}


if __name__ == "__main__":
    try:
        print(json.dumps(inspect()))
    except (AttributeError, OSError):
        print("{}")
