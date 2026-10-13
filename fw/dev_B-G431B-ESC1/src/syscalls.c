/* syscalls.c - minimal newlib stubs (no file I/O; stdout is not used, see uart.c) */
#include <errno.h>
#include <sys/stat.h>
#include <stdint.h>

extern uint8_t _end;      /* from the linker script */
static uint8_t *heap_end;

void *_sbrk(int incr)
{
    /* Heap is unused by design; allow small allocations from newlib internals only. */
    if (!heap_end) heap_end = &_end;
    uint8_t *prev = heap_end;
    if ((uintptr_t)(heap_end + incr) > 0x20005800u) { errno = ENOMEM; return (void *)-1; }
    heap_end += incr;
    return prev;
}
int _write(int fd, const void *buf, int len) { (void)fd; (void)buf; return len; }
int _read(int fd, void *buf, int len) { (void)fd; (void)buf; (void)len; return 0; }
int _close(int fd) { (void)fd; return -1; }
int _lseek(int fd, int off, int whence) { (void)fd; (void)off; (void)whence; return 0; }
int _fstat(int fd, struct stat *st) { (void)fd; st->st_mode = S_IFCHR; return 0; }
int _isatty(int fd) { (void)fd; return 1; }
int _getpid(void) { return 1; }
int _kill(int pid, int sig) { (void)pid; (void)sig; errno = EINVAL; return -1; }
void _exit(int status) { (void)status; for (;;) {} }
