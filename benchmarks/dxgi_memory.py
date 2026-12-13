"""Read this diagnostic process's DXGI memory budget and usage."""

import ctypes as c
import os
from uuid import UUID


_FACTORY1 = UUID("770aae78-f26f-4dba-a829-253c83d1b387")
_ADAPTER3 = UUID("645967a4-1392-4310-a798-8053ce3e93fd")
_NOT_FOUND = 0x887A0002


class _AdapterDesc(c.Structure):
    _fields_ = [("description", c.c_wchar * 128), ("vendor", c.c_uint), ("device", c.c_uint),
                ("subsystem", c.c_uint), ("revision", c.c_uint), ("dedicated_video", c.c_size_t),
                ("dedicated_system", c.c_size_t), ("shared", c.c_size_t),
                ("luid_low", c.c_uint32), ("luid_high", c.c_int32), ("flags", c.c_uint)]


class _MemoryInfo(c.Structure):
    _fields_ = [(field, c.c_uint64) for field in ("budget", "usage", "reservable", "reservation")]


def _slot(instance, index, result, *args):
    vtable = c.cast(instance, c.POINTER(c.POINTER(c.c_void_p))).contents
    return c.WINFUNCTYPE(result, c.c_void_p, *args)(vtable[index])


def _release(instance):
    if instance:
        _slot(instance, 2, c.c_ulong)(instance)


class DxgiMemory:
    """Enumerate once. Query both segment groups of node zero in this process."""

    def __init__(self):
        self._adapters = []
        self.error = None
        if os.name != "nt":
            self.error = "DXGI requires Windows."
            return
        factory = c.c_void_p()
        try:
            create = c.WinDLL("dxgi").CreateDXGIFactory1
            create.argtypes = (c.c_void_p, c.POINTER(c.c_void_p))
            create.restype = c.c_long
            guid = c.create_string_buffer(_FACTORY1.bytes_le)
            status = create(guid, c.byref(factory))
            if status < 0:
                self.error = f"CreateDXGIFactory1: 0x{status & 0xffffffff:08X}"
                return
            enumerate_adapter = _slot(factory, 12, c.c_long, c.c_uint, c.POINTER(c.c_void_p))
            for index in range(16):
                adapter = c.c_void_p()
                status = enumerate_adapter(factory, index, c.byref(adapter))
                if status & 0xffffffff == _NOT_FOUND:
                    break
                if status < 0:
                    self.error = f"EnumAdapters1: 0x{status & 0xffffffff:08X}"
                    break
                try:
                    self._add(adapter, index)
                finally:
                    _release(adapter)
        except (AttributeError, OSError) as error:
            self.error = f"DXGI unavailable ({type(error).__name__})."
        finally:
            _release(factory)

    def _add(self, adapter, index):
        desc = _AdapterDesc()
        if _slot(adapter, 10, c.c_long, c.POINTER(_AdapterDesc))(adapter, c.byref(desc)) < 0:
            return
        queried = c.c_void_p()
        guid = c.create_string_buffer(_ADAPTER3.bytes_le)
        status = _slot(adapter, 0, c.c_long, c.c_void_p, c.POINTER(c.c_void_p))(adapter, guid, c.byref(queried))
        if status < 0:
            return
        info = {"adapter": desc.description, "index": index, "vendor_id": desc.vendor, "device_id": desc.device,
                "software": bool(desc.flags & 2), "dedicated_capacity_bytes": desc.dedicated_video,
                "shared_capacity_bytes": desc.shared,
                "luid": f"{desc.luid_high & 0xffffffff:08x}:{desc.luid_low:08x}"}
        self._adapters.append((queried, info))

    def sample(self):
        result = []
        for adapter, info in self._adapters:
            row = dict(info)
            query = _slot(adapter, 14, c.c_long, c.c_uint, c.c_uint, c.POINTER(_MemoryInfo))
            for index, name in enumerate(("local", "non_local")):
                memory = _MemoryInfo()
                status = query(adapter, 0, index, c.byref(memory))
                row[name] = ({"usage_bytes": memory.usage, "budget_bytes": memory.budget}
                             if status >= 0 else {"error": f"0x{status & 0xffffffff:08X}"})
            result.append(row)
        return {"adapters": result, "error": self.error}

    def close(self):
        for adapter, _ in self._adapters:
            _release(adapter)
        self._adapters.clear()
