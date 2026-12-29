#pragma once
#include "Contract.h"

namespace observer {
enum class Edition { se, vr };

// This descriptor is both registered with the host and exported by the
// offline contract test. Keep provider-specific requests out of the other edition.
inline json InputSchema(Edition edition) {
    const json formSchema{{"oneOf",json::array({
        json{{"type","integer"},{"minimum",1},{"maximum",4294967295ULL}},
        json{{"type","string"},{"pattern","^0x[0-9a-fA-F]{1,8}$"}}})}};
    json schema{{"type","object"},{"additionalProperties",false},
        {"properties",{{"kind",{{"const","world_observer"}}},{"action",{{"enum",{"snapshot","capabilities"}}}},
            {"refs",{{"type","array"},{"maxItems",16},{"items",formSchema}}},
            {"nodes",{{"type","array"},{"maxItems",64},{"items",{{"type","object"},{"additionalProperties",false},
                {"required",{"ref","name"}},{"properties",{{"ref",formSchema},{"name",{{"type","string"},{"minLength",1},{"maxLength",128}}},
                    {"firstPerson",{{"type","boolean"}}}}}}}}},
            {"timeoutMs",{{"type","integer"},{"minimum",100},{"maximum",3000}}}}}};
    if (edition == Edition::vr) {
        schema["properties"]["actorState"] = {{"type","boolean"}};
        schema["properties"]["physics"]={{"type","object"},{"additionalProperties",false},{"required",{"refs"}},
            {"properties",{{"refs",{{"type","array"},{"minItems",1},{"maxItems",16},{"items",formSchema}}},
                           {"afterSequence",{{"type","integer"},{"minimum",0}}},
                           {"captureAction",{{"enum",{"start","read"}}}},{"captureId",{{"type","string"},{"pattern","^[0-9a-f]{32}$"}}},
                           {"captureWindowMs",{{"type","integer"},{"minimum",100},{"maximum",60000}}},
                           {"maximumSamples",{{"type","integer"},{"minimum",1},{"maximum",256}}}}}};
    } else {
        schema["properties"]["actors"]={{"type","boolean"}};
        schema["properties"]["cbpc"]={{"type","boolean"}};
        schema["properties"]["skee"]={{"type","object"},{"additionalProperties",false},{"required",{"refs","morphs"}},
            {"properties",{{"refs",{{"type","array"},{"minItems",1},{"maxItems",16},{"items",formSchema}}},
                {"morphs",{{"type","array"},{"minItems",1},{"maxItems",32},{"items",{{"type","string"},{"minLength",1},{"maxLength",128}}}}}}}};
        schema["properties"]["obody"]={{"type","object"},{"additionalProperties",false},
            {"properties",{{"refs",{{"type","array"},{"minItems",1},{"maxItems",16},{"items",formSchema}}},
                {"afterSequence",{{"type","integer"},{"minimum",0}}},
                {"maximumEvents",{{"type","integer"},{"minimum",1},{"maximum",256}}}}}};
    }
    return schema;
}
}
