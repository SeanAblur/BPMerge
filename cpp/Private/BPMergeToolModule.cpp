// Copyright (c) 2026 xkdlaldfjtnl. MIT licensed.
#include "BPMergeToolModule.h"

#define LOCTEXT_NAMESPACE "FBPMergeToolModule"

void FBPMergeToolModule::StartupModule()
{
    // Module loaded — UBPGraphSurgery UFUNCTIONs become available to Python via
    // `unreal.BPGraphSurgery.<MethodName>(...)`.
}

void FBPMergeToolModule::ShutdownModule()
{
}

#undef LOCTEXT_NAMESPACE

IMPLEMENT_MODULE(FBPMergeToolModule, BPMergeTool)
