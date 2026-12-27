"""Bounded, read-only LAN camera capture. Never include credentials in errors."""
import io
import ipaddress
import socket
import ssl
import struct
import subprocess
import time
import warnings
from urllib.parse import quote

SNAPSHOT_SIZE = (640, 360)
MAX_JPEG_BYTES = 2 * 1024 * 1024
MAX_IMAGE_PIXELS = 4096 * 4096
TLS_MODELS = frozenset({"P1S", "P1P", "A1", "A1 MINI"})
RTSPS_MODELS = frozenset({"X1", "X1C", "X1E", "H2D", "H2S", "H2C", "X2D", "P2S"})


class CameraError(Exception):
    """A fixed, credential-free failure code for the UI and worker."""


def validate_jpeg(data):
    if (
        not 4 <= len(data) <= MAX_JPEG_BYTES
        or not data.startswith(b"\xff\xd8")
        or not data.endswith(b"\xff\xd9")
    ):
        raise CameraError("invalid_frame")
    return data


def normalize_snapshot(data):
    """Letterbox every camera image to one exact size; reject oversized inputs."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    validate_jpeg(data)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                if image.format != "JPEG" or image.width * image.height > MAX_IMAGE_PIXELS:
                    raise CameraError("invalid_frame")
                image.load()
                oriented = ImageOps.exif_transpose(image).convert("RGB")
                fitted = ImageOps.pad(
                    oriented, SNAPSHOT_SIZE, method=Image.Resampling.LANCZOS,
                    color=(16, 20, 26),
                )
                output = io.BytesIO()
                fitted.save(output, format="JPEG", quality=80)
                return output.getvalue()
    except (
        UnidentifiedImageError, OSError, ValueError,
        Image.DecompressionBombWarning, Image.DecompressionBombError,
    ):
        raise CameraError("invalid_frame") from None


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise CameraError("timeout")
    return remaining


def _read_exact(stream, size, deadline):
    chunks = bytearray()
    while len(chunks) < size:
        stream.settimeout(_remaining(deadline))
        chunk = stream.recv(min(size - len(chunks), 65536))
        if not chunk:
            raise CameraError("incomplete_frame")
        chunks.extend(chunk)
    return bytes(chunks)


def _capture_tls(ip, access_code):
    deadline = time.monotonic() + 4.0
    password = access_code.encode("ascii")
    if not password or len(password) > 32:
        raise CameraError("invalid_config")
    auth = struct.pack("<IIII32s32s", 0x40, 0x3000, 0, 0, b"bblp", password)
    # Printer LAN certificates are self-signed, as on the existing MQTT connection.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((ip, 6000), timeout=_remaining(deadline)) as connection:
        connection.settimeout(_remaining(deadline))
        with context.wrap_socket(connection, server_hostname=ip) as stream:
            stream.settimeout(_remaining(deadline))
            stream.sendall(auth)
            header = _read_exact(stream, 16, deadline)
            frame_size = struct.unpack("<I", header[:4])[0]
            if not 4 <= frame_size <= MAX_JPEG_BYTES:
                raise CameraError("invalid_frame")
            return validate_jpeg(_read_exact(stream, frame_size, deadline))


def _capture_rtsps(ip, access_code):
    host = f"[{ip}]" if ":" in ip else ip
    url = f"rtsps://bblp:{quote(access_code, safe='')}@{host}:322/streaming/live/1"
    # One frame, one decoder thread, no disk output, and no credential-bearing stderr.
    result = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
            "-rtsp_transport", "tcp", "-threads", "1", "-i", url,
            "-an", "-frames:v", "1", "-vf",
            "scale=640:360:force_original_aspect_ratio=decrease",
            "-threads", "1", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
        ],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=5.5, check=False,
    )
    if result.returncode != 0:
        raise CameraError("capture_failed")
    return validate_jpeg(result.stdout)


def capture_snapshot(printer):
    """Return a normalized JPEG; only camera authentication/read operations occur."""
    model = str(printer.get("model", "")).upper().strip()
    if model not in TLS_MODELS | RTSPS_MODELS:
        raise CameraError("unsupported_model")
    try:
        ip = str(ipaddress.ip_address(printer["ip"]))
        access_code = printer["access_code"]
        if not isinstance(access_code, str) or not access_code:
            raise CameraError("invalid_config")
        data = (
            _capture_tls(ip, access_code) if model in TLS_MODELS
            else _capture_rtsps(ip, access_code)
        )
        return normalize_snapshot(data)
    except (socket.timeout, subprocess.TimeoutExpired):
        raise CameraError("timeout") from None
    except (KeyError, ValueError, UnicodeError):
        raise CameraError("invalid_config") from None
    except OSError:
        raise CameraError("capture_failed") from None
