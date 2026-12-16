import ctypes
import os
import signal


def stop_with_parent(parent):
    # Linux clears this setting on fork; each long-lived child installs it itself.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), 'PR_SET_PDEATHSIG failed')
    if os.getppid() != parent:
        raise RuntimeError('parent exited before child startup')
