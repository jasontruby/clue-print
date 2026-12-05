"""Fail-closed, log-redacting supervisor wrapper for go2rtc (SEC-02 / SEC-04)."""
import os
import signal
import subprocess
import sys
import urllib.parse

from app.camera_control import (
    get_go2rtc_runtime_config_path,
    is_cameras_enabled,
    load_printers_config,
    remove_runtime_go2rtc_config,
    write_runtime_go2rtc_config,
)
from app.log_sanitizer import SecretRedactingFilter

GO2RTC_BINARY = "/usr/local/bin/go2rtc"


def _build_redactor(printers) -> SecretRedactingFilter:
    secrets = []
    for printer in printers or ():
        if not isinstance(printer, dict):
            continue
        code = printer.get("access_code", "")
        serial = printer.get("serial", "")
        if isinstance(code, str) and code:
            secrets.append(code)
            encoded = urllib.parse.quote(code.strip(), safe="")
            if encoded:
                secrets.append(encoded)
        if isinstance(serial, str) and serial:
            secrets.append(serial)
    return SecretRedactingFilter(secrets)


def run(
    go2rtc_binary=None,
    state_path=None,
    printers_config_path=None,
    runtime_config_path=None,
    popen_cls=subprocess.Popen,
    out_stream=None,
) -> int:
    """Launch go2rtc only when enabled, scrubbing all output and purging config on exit."""
    stream = out_stream if out_stream is not None else sys.stdout
    binary = go2rtc_binary or os.environ.get("GO2RTC_BINARY", GO2RTC_BINARY)
    config_target = (
        runtime_config_path
        if runtime_config_path is not None
        else get_go2rtc_runtime_config_path()
    )

    if not is_cameras_enabled(state_path=state_path):
        remove_runtime_go2rtc_config(config_path=config_target)
        stream.write("go2rtc-runner: cameras are disabled; exiting without launch.\n")
        stream.flush()
        return 0

    printers = load_printers_config(config_path=printers_config_path)
    redactor = _build_redactor(printers)
    written_config = write_runtime_go2rtc_config(printers, config_path=config_target)

    proc = None
    terminated_by_signal = False

    def _handle_stop(signum, _frame):
        nonlocal terminated_by_signal
        terminated_by_signal = True
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    prev_sigterm = None
    prev_sigint = None
    installed_signals = False
    try:
        try:
            prev_sigterm = signal.signal(signal.SIGTERM, _handle_stop)
            prev_sigint = signal.signal(signal.SIGINT, _handle_stop)
            installed_signals = True
        except ValueError:
            # signal.signal only works from the main thread (e.g. unit tests)
            installed_signals = False

        proc = popen_cls(
            [str(binary), "-config", str(written_config)],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

        if proc.stdout is not None:
            for line in proc.stdout:
                stream.write(redactor._scrub(line))
                stream.flush()

        returncode = proc.wait()
        return 0 if terminated_by_signal else int(returncode)
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except (OSError, subprocess.SubprocessError):
                try:
                    proc.kill()
                except OSError:
                    pass
        if installed_signals:
            try:
                if prev_sigterm is not None:
                    signal.signal(signal.SIGTERM, prev_sigterm)
                if prev_sigint is not None:
                    signal.signal(signal.SIGINT, prev_sigint)
            except ValueError:
                pass
        remove_runtime_go2rtc_config(config_path=written_config)


if __name__ == "__main__":
    sys.exit(run())
