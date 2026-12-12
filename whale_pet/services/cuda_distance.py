"""Windows CUDA driver bridge for the fast-track distance operator."""

import atexit
import ctypes as ct
from contextlib import contextmanager

import numpy as np

from whale_pet.config import ROOT


class CudaError(RuntimeError):
    pass


class CudaDistance:
    """Own one context reference and reuse the same device buffers across samples."""

    def __init__(self, prototypes):
        self.driver = ct.WinDLL("nvcuda.dll")
        self.device = ct.c_int()
        self.context = ct.c_void_p()
        self.module = ct.c_void_p()
        self.kernel = ct.c_void_p()
        self.buffer = ct.c_uint64()
        self.rows, self.columns = prototypes.shape
        self._call("cuInit", 0)
        self._call("cuDeviceGet", ct.byref(self.device), 0)
        name = ct.create_string_buffer(128)
        self._call("cuDeviceGetName", name, len(name), self.device)
        self.name = name.value.decode("ascii", errors="replace")
        self._call("cuDevicePrimaryCtxRetain", ct.byref(self.context), self.device)
        try:
            with self._current_context():
                ptx = ct.create_string_buffer((ROOT / "assets" / "cuda" / "intent_distance.ptx").read_bytes())
                self._call("cuModuleLoadData", ct.byref(self.module), ptx)
                self._call("cuModuleGetFunction", ct.byref(self.kernel), self.module, b"intent_distance")
                vector_bytes = self.columns * prototypes.itemsize
                output_bytes = self.rows * prototypes.itemsize
                self._call("cuMemAlloc_v2", ct.byref(self.buffer),
                           ct.c_size_t(prototypes.nbytes + 2 * vector_bytes + output_bytes))
                self._call("cuMemcpyHtoD_v2", self.buffer, ct.c_void_p(prototypes.ctypes.data),
                           ct.c_size_t(prototypes.nbytes))
                self.features = ct.c_uint64(self.buffer.value + prototypes.nbytes)
                self.mask = ct.c_uint64(self.features.value + vector_bytes)
                self.output = ct.c_uint64(self.mask.value + vector_bytes)
        except (CudaError, OSError):
            self.close()
            raise
        atexit.register(self.close)

    def _call(self, name, *args):
        code = getattr(self.driver, name)(*args)
        if code:
            error = ct.c_char_p()
            self.driver.cuGetErrorName(code, ct.byref(error))
            detail = error.value.decode("ascii") if error.value else str(code)
            raise CudaError(f"{name}: {detail}")

    @contextmanager
    def _current_context(self):
        self._call("cuCtxPushCurrent_v2", self.context)
        try:
            yield
        finally:
            self._call("cuCtxPopCurrent_v2", ct.byref(ct.c_void_p()))

    def compute(self, features, mask):
        scores = np.empty(self.rows, dtype=np.float32)
        inputs = np.asarray((features, mask), dtype=np.float32)
        arguments = (self.buffer, self.features, self.mask, self.output,
                     ct.c_uint(self.rows), ct.c_uint(self.columns))
        pointers = (ct.c_void_p * len(arguments))(*(ct.addressof(arg) for arg in arguments))
        with self._current_context():
            self._call("cuMemcpyHtoD_v2", self.features, ct.c_void_p(inputs.ctypes.data),
                       ct.c_size_t(inputs.nbytes))
            self._call("cuLaunchKernel", self.kernel, 1, 1, 1, 32, 1, 1, 0, ct.c_void_p(),
                       pointers, ct.c_void_p())
            self._call("cuMemcpyDtoH_v2", ct.c_void_p(scores.ctypes.data), self.output, ct.c_size_t(scores.nbytes))
        return scores

    def close(self):
        if not self.context:
            return
        atexit.unregister(self.close)
        try:
            if self.driver.cuCtxPushCurrent_v2(self.context) == 0:
                try:
                    if self.buffer:
                        self.driver.cuMemFree_v2(self.buffer)
                    if self.module:
                        self.driver.cuModuleUnload(self.module)
                finally:
                    self.driver.cuCtxPopCurrent_v2(ct.byref(ct.c_void_p()))
        finally:
            self.driver.cuDevicePrimaryCtxRelease_v2(self.device)
            self.context = ct.c_void_p()
