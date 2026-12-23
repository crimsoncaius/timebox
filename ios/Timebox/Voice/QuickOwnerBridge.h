#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
// Only called on the Quick owner queue. The verified graph takes one 64-token input.
bool TBQuickOwnerScore(const char *path, const int64_t *ids, float *scores);
#ifdef __cplusplus
}
#endif
