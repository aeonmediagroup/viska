/*
 * CI-only substitute for Windows' AVICAP32.dll on GitLab's headless server.
 * PyAV's FFmpeg wheel imports these legacy video-capture entry points even
 * during file-only audio transcription. This DLL is NEVER shipped with Viska.
 */
#include <windows.h>

__declspec(dllexport) HWND WINAPI capCreateCaptureWindowA(
    LPCSTR name, DWORD style, int x, int y, int width, int height,
    HWND parent, int id
) {
    (void)name;
    (void)style;
    (void)x;
    (void)y;
    (void)width;
    (void)height;
    (void)parent;
    (void)id;
    return NULL;
}

__declspec(dllexport) BOOL WINAPI capGetDriverDescriptionA(
    WORD index, LPSTR name, int name_size, LPSTR version, int version_size
) {
    (void)index;
    (void)name;
    (void)name_size;
    (void)version;
    (void)version_size;
    return FALSE;
}
