// SysINFO GPU Stress — HLSL-ядро: тяжёлые float-операции
// (sqrt/rsqrt/sin/cos/exp/log), 128 итераций на поток,
// 4096x4096 потоков на dispatch.
#define ITERS 128

RWTexture2D<float4> g_out : register(u0);

[numthreads(32, 32, 1)]
void main(uint3 id : SV_DispatchThreadID)
{
    float4 v = float4(float(id.x) * 1e-4f, float(id.y) * 1e-4f, 1.0f, 2.0f);
    for (int i = 0; i < ITERS; i++)
    {
        v = v * 1.000001f + 0.000001f;
        v.x = sqrt(v.x) + rsqrt(v.x + 1.0f);
        v.y = sin(v.y) + cos(v.y * 1.001f);
        v.z = exp(v.z * 0.0001f) + log(v.z + 1.0f);
        v.w = v.w * 0.999999f + 0.000002f;
    }
    // анти-оптимизация: результат уходит в UAV
    g_out[id.xy] = v;
}
