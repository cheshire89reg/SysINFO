// SysINFO GPU Stress — D3D11 compute-нагрузка для SysINFO.
// Честная нагрузка на вычислительные ядра GPU (compute-шадер,
// 4096x4096 потоков, сотни диспатчей в секунду, без окна).
// Запуск:  GPUStress.exe <stress.fxo> [--stop <stop-файл>]
// Завершение: появление stop-файла (<=1 с) или TerminateProcess родителем.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <d3d11.h>
#include <stdio.h>

#pragma comment(lib, "d3d11.lib")

int wmain(int argc, wchar_t** argv)
{
    if (argc < 2)
        return 1;
    const wchar_t* fxo = argv[1];
    wchar_t stop_path[MAX_PATH] = L"";
    if (argc >= 4 && _wcsicmp(argv[2], L"--stop") == 0)
        wcscpy_s(stop_path, MAX_PATH, argv[3]);

    HANDLE h = CreateFileW(fxo, GENERIC_READ, FILE_SHARE_READ, 0,
                           OPEN_EXISTING, 0, 0);
    if (h == INVALID_HANDLE_VALUE)
        return 2;
    DWORD sz = GetFileSize(h, 0);
    if (sz == 0 || sz == INVALID_FILE_SIZE || sz > (1u << 20)) {
        CloseHandle(h);
        return 2;
    }
    BYTE* code = (BYTE*)malloc(sz);
    DWORD rd = 0;
    if (!ReadFile(h, code, sz, &rd, 0) || rd != sz) {
        free(code);
        CloseHandle(h);
        return 2;
    }
    CloseHandle(h);

    ID3D11Device* dev = 0;
    ID3D11DeviceContext* ctx = 0;
    HRESULT hr = D3D11CreateDevice(0, D3D_DRIVER_TYPE_HARDWARE, 0,
                                   D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                                   0, 0, D3D11_SDK_VERSION,
                                   &dev, 0, &ctx);
    if (FAILED(hr)) {
        free(code);
        return 3;
    }

    // 4096x4096 RGBA32F — цель записи шадера
    ID3D11Texture2D* tex = 0;
    D3D11_TEXTURE2D_DESC td = {0};
    td.Width = 4096;
    td.Height = 4096;
    td.MipLevels = 1;
    td.ArraySize = 1;
    td.Format = DXGI_FORMAT_R32G32B32A32_FLOAT;
    td.SampleDesc.Count = 1;
    td.Usage = D3D11_USAGE_DEFAULT;
    td.BindFlags = D3D11_BIND_UNORDERED_ACCESS;
    hr = dev->CreateTexture2D(&td, 0, &tex);
    if (FAILED(hr)) {
        free(code);
        dev->Release();
        ctx->Release();
        return 4;
    }
    ID3D11UnorderedAccessView* uav = 0;
    D3D11_UNORDERED_ACCESS_VIEW_DESC ud = {0};
    ud.Format = DXGI_FORMAT_R32G32B32A32_FLOAT;
    ud.ViewDimension = D3D11_UAV_DIMENSION_TEXTURE2D;
    ud.Texture2D.MipSlice = 0;
    hr = dev->CreateUnorderedAccessView(tex, &ud, &uav);
    if (FAILED(hr)) {
        free(code);
        tex->Release();
        dev->Release();
        ctx->Release();
        return 5;
    }

    ID3D11ComputeShader* cs = 0;
    hr = dev->CreateComputeShader(code, sz, 0, &cs);
    free(code);
    if (FAILED(hr)) {
        uav->Release();
        tex->Release();
        dev->Release();
        ctx->Release();
        return 6;
    }

    const DWORD GRID = 4096;   // потоков на сторону
    const DWORD ITERS = 256;   // диспатчей за проход

    while (1) {
        if (stop_path[0] &&
            GetFileAttributesW(stop_path) != INVALID_FILE_ATTRIBUTES)
            break;
        for (DWORD i = 0; i < ITERS; i++) {
            ctx->CSSetUnorderedAccessViews(0, 1, &uav, 0);
            ctx->CSSetShader(cs, 0, 0);
            ctx->Dispatch(GRID, GRID, 1);
        }
        ctx->Flush();
        Sleep(0);
    }

    cs->Release();
    uav->Release();
    tex->Release();
    ctx->Release();
    dev->Release();
    return 0;
}
