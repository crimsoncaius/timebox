#include "QuickOwnerBridge.h"
#include <onnxruntime/onnxruntime_cxx_api.h>
#include <algorithm>
#include <array>

bool TBQuickOwnerScore(const char *path, const int64_t *ids, float *scores) {
    try {
        static Ort::Env env(ORT_LOGGING_LEVEL_ERROR, "QuickOwner");
        static Ort::Session session = [path] {
            Ort::SessionOptions options;
            options.SetIntraOpNumThreads(2).SetInterOpNumThreads(1);
            return Ort::Session(env, path, options);
        }();
        auto cpu = Ort::MemoryInfo::CreateCpu(OrtArenaAllocator, OrtMemTypeDefault);
        std::array<int64_t, 64> tokens;
        std::copy_n(ids, 64, tokens.begin());
        std::array<bool, 64> mask;
        std::transform(tokens.begin(), tokens.end(), mask.begin(), [](int64_t id) { return id != 50283; });
        const int64_t shape[] = {1, 64};
        Ort::Value inputs[] = {
            Ort::Value::CreateTensor<int64_t>(cpu, tokens.data(), 64, shape, 2),
            Ort::Value::CreateTensor<bool>(cpu, mask.data(), 64, shape, 2)
        };
        const char *names[] = {"ids", "pad_mask"};
        const char *outputs[] = {"owner_probabilities"};
        auto result = session.Run(Ort::RunOptions{nullptr}, names, inputs, 2, outputs, 1);
        const auto info = result[0].GetTensorTypeAndShapeInfo();
        if (info.GetElementCount() != 13 || info.GetElementType() != ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT) return false;
        std::copy_n(result[0].GetTensorData<float>(), 13, scores);
        return true;
    } catch (const std::exception &) {
        return false;
    }
}
