#include <stdio.h>
#include <windows.h>

static CRITICAL_SECTION cs;
static volatile LONG counter;
static long long totals[4];
static HANDLE ready_evt, go_evt;
static DWORD tls_slot;
static int tls_cleared[4];

static DWORD WINAPI worker(LPVOID p)
{
    int id = (int)(INT_PTR)p;
    TlsSetValue(tls_slot, (LPVOID)(INT_PTR)(id + 1));
    SetEvent(ready_evt);
    WaitForSingleObject(go_evt, INFINITE);
    tls_cleared[id] = TlsGetValue(tls_slot) == NULL;
    for (int i = 0; i < 20000; i++) {
        InterlockedIncrement(&counter);
        EnterCriticalSection(&cs);
        totals[id] += i % (id + 3);
        LeaveCriticalSection(&cs);
        if (i % 1000 == 0) Sleep(0);
    }
    return 100 + id;
}

int main(void)
{
    InitializeCriticalSection(&cs);
    ready_evt = CreateEventW(NULL, FALSE, FALSE, NULL);
    go_evt = CreateEventW(NULL, TRUE, FALSE, NULL);
    tls_slot = TlsAlloc();
    HANDLE th[4];
    for (int i = 0; i < 4; i++) {
        th[i] = CreateThread(NULL, 0, worker, (LPVOID)(INT_PTR)i, 0, NULL);
        WaitForSingleObject(ready_evt, INFINITE);
    }
    TlsFree(tls_slot);
    tls_slot = TlsAlloc();
    SetEvent(go_evt);
    WaitForMultipleObjects(4, th, TRUE, INFINITE);
    for (int i = 0; i < 4; i++) {
        DWORD code = 0;
        GetExitCodeThread(th[i], &code);
        printf("thread %d exit %lu total %lld\n", i, code, totals[i]);
        CloseHandle(th[i]);
    }
    printf("counter %ld\n", counter);
    printf("released TLS cleared %d %d %d %d\n", tls_cleared[0], tls_cleared[1], tls_cleared[2], tls_cleared[3]);
    TlsFree(tls_slot);
    return 0;
}
