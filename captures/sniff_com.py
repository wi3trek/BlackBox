"""Log serial ReadFile/WriteFile traffic inside EID Mission Control.

This only observes bytes the official program already sends. It does not
write to the port and it does not change the hooked calls.
"""

from __future__ import annotations

import datetime
import sys
import time
from pathlib import Path

import frida

LOG = Path(__file__).with_name("com11-live.log")
PID_NAME = "EIDMissionControl.exe"

JS = r"""
const GetFileType = new NativeFunction(
  Process.getModuleByName('kernel32.dll').getExportByName('GetFileType'),
  'uint32', ['pointer']);
const GetLastError = new NativeFunction(
  Process.getModuleByName('kernel32.dll').getExportByName('GetLastError'),
  'uint32', []);
const SetLastError = new NativeFunction(
  Process.getModuleByName('kernel32.dll').getExportByName('SetLastError'),
  'void', ['uint32']);
const FILE_TYPE_CHAR = 2;
const ERROR_IO_PENDING = 997;
const serialHandles = {};
const pendingReads = {};

function isSerial(handle) {
  const key = handle.toString();
  if (Object.prototype.hasOwnProperty.call(serialHandles, key)) {
    return serialHandles[key];
  }
  const saved = GetLastError();
  let serial = false;
  try {
    serial = GetFileType(handle) === FILE_TYPE_CHAR;
  } catch (e) {
    serial = false;
  }
  SetLastError(saved);
  serialHandles[key] = serial;
  return serial;
}

function emit(dir, handle, ptr, length) {
  if (length <= 0 || length > 8192) return;
  let data = null;
  try {
    data = ptr.readByteArray(length);
  } catch (e) {
    return;
  }
  send({dir: dir, handle: handle.toString(), len: length}, data);
}

function bytesNow(explicitPtr, overlapped) {
  if (explicitPtr && !explicitPtr.isNull()) {
    try { return explicitPtr.readU32(); } catch (e) {}
  }
  if (overlapped && !overlapped.isNull()) {
    try { return overlapped.add(Process.pointerSize).readU32(); } catch (e) {}
  }
  return 0;
}

function hookWrite(addr) {
  Interceptor.attach(addr, {
    onEnter(args) {
      const handle = args[0];
      if (!isSerial(handle)) return;
      emit('W', handle, args[1], args[2].toInt32());
    }
  });
}

function hookRead(addr) {
  Interceptor.attach(addr, {
    onEnter(args) {
      this.handle = args[0];
      this.buf = args[1];
      this.countPtr = args[3];
      this.ov = args[4];
      this.serial = isSerial(this.handle);
    },
    onLeave(retval) {
      if (!this.serial) return;
      const err = GetLastError();
      const pending = retval.toInt32() === 0 && err === ERROR_IO_PENDING;
      if (pending && this.ov && !this.ov.isNull()) {
        pendingReads[this.ov.toString()] = {handle: this.handle, buf: this.buf};
        return;
      }
      if (retval.toInt32() === 0) return;
      emit('R', this.handle, this.buf, bytesNow(this.countPtr, this.ov));
    }
  });
}

function hookOverlapped(addr) {
  Interceptor.attach(addr, {
    onEnter(args) {
      this.ov = args[1];
      this.countPtr = args[2];
    },
    onLeave(retval) {
      if (!this.ov || this.ov.isNull()) return;
      const key = this.ov.toString();
      const pending = pendingReads[key];
      if (!pending) return;
      delete pendingReads[key];
      if (retval.toInt32() === 0) return;
      emit('R', pending.handle, pending.buf, bytesNow(this.countPtr, this.ov));
    }
  });
}

const kernelbase = Process.getModuleByName('kernelbase.dll');
hookWrite(kernelbase.getExportByName('WriteFile'));
hookRead(kernelbase.getExportByName('ReadFile'));
hookOverlapped(kernelbase.getExportByName('GetOverlappedResult'));
const overlappedEx = kernelbase.findExportByName('GetOverlappedResultEx');
if (overlappedEx !== null) hookOverlapped(overlappedEx);
send({dir: 'READY'});
"""


def main() -> None:
    device = frida.get_local_device()
    pid = next(proc.pid for proc in device.enumerate_processes() if proc.name == PID_NAME)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(f"\n# attach pid {pid} {datetime.datetime.now(datetime.timezone.utc).isoformat()}\n")
    session = frida.attach(pid)
    script = session.create_script(JS)

    def on_message(message, data) -> None:
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%H:%M:%S.%f")[:-3]
        if message["type"] == "send":
            payload = message["payload"]
            if isinstance(payload, dict) and payload.get("dir") == "READY":
                line = f"{stamp} READY\n"
            else:
                blob = data.hex(" ") if data else ""
                line = f"{stamp} {payload.get('dir')} h={payload.get('handle')} n={payload.get('len')} {blob}\n"
        else:
            line = f"{stamp} {message}\n"
        with LOG.open("a", encoding="utf-8") as handle:
            handle.write(line)
        sys.stdout.write(line)
        sys.stdout.flush()

    script.on("message", on_message)
    script.load()
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        session.detach()


if __name__ == "__main__":
    main()
