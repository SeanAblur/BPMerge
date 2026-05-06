// Copyright (c) 2026 xkdlaldfjtnl. MIT licensed.
#pragma once

#include "CoreMinimal.h"
#include "Modules/ModuleManager.h"

class FBPMergeToolModule : public IModuleInterface
{
public:
    virtual void StartupModule() override;
    virtual void ShutdownModule() override;
};
