// Copyright (c) 2026 xkdlaldfjtnl. MIT licensed.
//
// BPMergeTool — UE 5.2.1 editor-only module exposing C++ primitives that the
// Python `lib/` layer drives via `unreal.BPGraphSurgery`.
//
// This module is intended to live under `<YourProject>/Source/BPMergeTool/`.
// Add it to your `<YourProject>.uproject` Modules array and build the editor target.

using UnrealBuildTool;

public class BPMergeTool : ModuleRules
{
    public BPMergeTool(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;

        PrivateDependencyModuleNames.AddRange(new string[]
        {
            "Core",
            "CoreUObject",
            "Engine",
            "BlueprintGraph",
            "UnrealEd",
            "Json",
            "JsonUtilities",
            "AssetRegistry",
            "UMG",
            "UMGEditor",
            "SlateCore",
        });
    }
}
