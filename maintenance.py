"""Trava de processo compartilhada pelo servidor e pelas ferramentas de manutenção."""
import os
from contextlib import contextmanager
from pathlib import Path


def data_directory():
    return Path(os.environ.get("FINANCEOS_DATA_DIR", str(Path(__file__).resolve().parent / "data"))).resolve()


@contextmanager
def database_lock(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    handle = (directory / ".financeos.lock").open("a+b")
    acquired = False
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0, 2)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as error:
                raise RuntimeError("O FinanceOS Pro está aberto. Encerre o servidor com Ctrl+C antes de continuar.") from error
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise RuntimeError("O FinanceOS Pro está aberto. Encerre o servidor com Ctrl+C antes de continuar.") from error
        acquired = True
        yield
    finally:
        if acquired:
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()
