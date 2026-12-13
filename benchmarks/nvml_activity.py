"""Optional Windows NVIDIA utilization sampler for the desktop benchmark."""

import ctypes as c
import os
from pathlib import Path


class Utilization(c.Structure):
    _fields_ = [("gpu", c.c_uint), ("memory", c.c_uint)]


class ProcessSample(c.Structure):
    _fields_ = [("pid", c.c_uint), ("timestamp_us", c.c_ulonglong), ("sm", c.c_uint),
                ("memory", c.c_uint), ("encoder", c.c_uint), ("decoder", c.c_uint)]


class NvmlActivity:
    def __init__(self, pid):
        self.pid = pid
        self.device = c.c_void_p()
        self.started = False
        self.error = None
        self.last_sample = 0
        self.buffer = (ProcessSample * 256)()
        self.driver = None
        if os.name != "nt":
            self.error = "Windows NVML unavailable."
            return
        try:
            path = Path(os.environ["SystemRoot"]) / "System32" / "nvml.dll"
            self.driver = c.CDLL(str(path))
            self.init = self._bind("nvmlInit_v2")
            self.shutdown = self._bind("nvmlShutdown")
            handle = self._bind("nvmlDeviceGetHandleByIndex_v2", c.c_uint, c.POINTER(c.c_void_p))
            self.adapter_rates = self._bind("nvmlDeviceGetUtilizationRates", c.c_void_p, c.POINTER(Utilization))
            self.process_rates = self._bind("nvmlDeviceGetProcessUtilization", c.c_void_p,
                                            c.POINTER(ProcessSample), c.POINTER(c.c_uint), c.c_ulonglong)
            if status := self.init():
                self.error = f"nvmlInit_v2:{status}"
                return
            self.started = True
            if status := handle(0, c.byref(self.device)):
                self.error = f"nvmlDeviceGetHandleByIndex_v2:{status}"
        except (OSError, AttributeError, KeyError) as error:
            self.error = type(error).__name__

    def _bind(self, name, *args):
        function = getattr(self.driver, name)
        function.argtypes = args
        function.restype = c.c_int
        return function

    def sample(self):
        if self.error:
            return {"error": self.error}
        aggregate = Utilization()
        adapter_status = self.adapter_rates(self.device, c.byref(aggregate))
        size = c.c_uint(len(self.buffer))
        process_status = self.process_rates(self.device, self.buffer, c.byref(size), self.last_sample)
        result = {"adapter_index": 0, "adapter_status": adapter_status, "process_status": process_status,
                  "adapter_gpu_percent": None, "adapter_memory_controller_percent": None,
                  "jarvis_root_samples": []}
        if adapter_status == 0:
            result.update(adapter_gpu_percent=aggregate.gpu, adapter_memory_controller_percent=aggregate.memory)
        if process_status == 0 and size.value <= len(self.buffer):
            for row in self.buffer[:size.value]:
                self.last_sample = max(self.last_sample, row.timestamp_us)
                if row.pid == self.pid:
                    result["jarvis_root_samples"].append({"timestamp_us": row.timestamp_us, "sm_percent": row.sm,
                                                         "memory_controller_percent": row.memory})
        return result

    def close(self):
        if self.started:
            self.started = False
            self.shutdown()
