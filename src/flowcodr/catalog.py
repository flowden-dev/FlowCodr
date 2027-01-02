"""The settings of C++ and C# projects: their names, their values, and where a project keeps
them."""

from __future__ import annotations

from dataclasses import dataclass

# groups of properties, everything else is the name of a tool
PROPERTIES = ("", "Globals", "Configuration")


@dataclass(frozen=True)
class Setting:
    """`place` is the group in the file: `Globals`, `Configuration`, `` for plain properties, or
    the name of a tool such as `ClCompile`."""

    name: str
    label: str
    place: str
    # text, list, lines, or choices as (value, label)
    kind: str = "text"
    choices: tuple[tuple[str, str], ...] = ()
    # what Visual Studio uses without the setting, as far as it is always the same
    usual: str = ""

    @property
    def key(self) -> str:
        return f"{self.place}/{self.name}"

    @property
    def inherited(self) -> str:
        """What stands for the entries from elsewhere in a list."""
        return f"$({self.name})" if self.place in PROPERTIES else f"%({self.name})"


def _text(name: str, label: str, place: str) -> Setting:
    return Setting(name, label, place)


def _list(name: str, label: str, place: str) -> Setting:
    return Setting(name, label, place, "list")


def _lines(name: str, label: str, place: str) -> Setting:
    return Setting(name, label, place, "lines")


def _switch(name: str, label: str, place: str, usual: str = "") -> Setting:
    return Setting(name, label, place, "choice", (("true", "Yes"), ("false", "No")), usual)


def _choice(name: str, label: str, place: str, choices: str, usual: str = "") -> Setting:
    """`choices` is `Value=Label` separated by `|`."""
    pairs = tuple(
        (value.strip(), (text or value).strip())
        for value, _, text in (c.partition("=") for c in choices.split("|"))
    )
    return Setting(name, label, place, "choice", pairs, usual)


C, L, K = "ClCompile", "Link", "Configuration"
R = "ResourceCompile"
_MACHINES = "NotSet=Not set|MachineX86=x86|MachineX64=x64|MachineARM=ARM|MachineARM64=ARM64|MachineARM64EC=ARM64EC"
CATALOG: tuple[tuple[str, str, tuple[Setting, ...]], ...] = (
    (
        "General",
        "sliders",
        (
            Setting("PlatformToolset", "Toolset", K, "toolset"),
            _text("WindowsTargetPlatformVersion", "Windows SDK", "Globals"),
            _choice(
                "LanguageStandard",
                "C++ standard",
                C,
                "Default|stdcpp14=C++14|stdcpp17=C++17|stdcpp20=C++20"
                "|stdcpp23preview=C++23 preview|stdcpplatest=Latest",
                "Default",
            ),
            _choice(
                "LanguageStandard_C",
                "C standard",
                C,
                "Default|stdc11=C11|stdc17=C17|stdclatest=Latest",
                "Default",
            ),
            _choice(
                "ConfigurationType",
                "Output",
                K,
                "Application=Program (.exe)|DynamicLibrary=Library (.dll)"
                "|StaticLibrary=Static library (.lib)|Utility|Makefile",
            ),
            Setting("TargetName", "Output name", "", usual="$(ProjectName)"),
            _text("TargetExt", "Output ending", ""),
            _text("OutDir", "Output folder", ""),
            _text("IntDir", "Temporary folder", ""),
            _choice("CharacterSet", "Characters", K, "Unicode|MultiByte=Multi-byte|NotSet=Not set"),
            _choice(
                "WholeProgramOptimization",
                "Whole program optimization",
                K,
                "true=Yes|false=No|PGInstrument=Profile, instrument"
                "|PGOptimize=Profile, optimize|PGUpdate=Profile, update",
            ),
            _switch("UseDebugLibraries", "Debug libraries", K),
            _choice("UseOfMfc", "MFC", K, "false=Off|Static|Dynamic=DLL", "false"),
            _choice("UseOfAtl", "ATL", K, "false=Off|Static|Dynamic=DLL", "false"),
            _choice("CLRSupport", ".NET support", K, "false=Off|true=On|NetCore=.NET", "false"),
            _text("VCToolsVersion", "Compiler version", K),
            _choice("PreferredToolArchitecture", "Compiler program", "", "x64=64-bit|x86=32-bit"),
            _text("RootNamespace", "Namespace", "Globals"),
            _text("WindowsTargetPlatformMinVersion", "Oldest Windows", "Globals"),
        ),
    ),
    (
        "Folders",
        "folder",
        (
            _list("IncludePath", "Include search path", ""),
            _list("ExternalIncludePath", "External include path", ""),
            _list("LibraryPath", "Library search path", ""),
            _list("ExecutablePath", "Program search path", ""),
            _list("ReferencePath", "Reference path", ""),
            _list("SourcePath", "Source path", ""),
            _list("ExcludePath", "Exclude path", ""),
            _text("ExtensionsToDeleteOnClean", "Deleted by Clean", ""),
        ),
    ),
    (
        "Compiler",
        "code",
        (
            _list("PreprocessorDefinitions", "Defines", C),
            _list("UndefinePreprocessorDefinitions", "Undefines", C),
            _list("AdditionalIncludeDirectories", "Include folders", C),
            _list("ForcedIncludeFiles", "Forced includes", C),
            _choice(
                "WarningLevel",
                "Warnings",
                C,
                "TurnOffAllWarnings=Off|Level1=Level 1|Level2=Level 2|Level3=Level 3"
                "|Level4=Level 4|EnableAllWarnings=All",
                "Level1",
            ),
            _switch("TreatWarningAsError", "Warnings are errors", C, "false"),
            _list("DisableSpecificWarnings", "Ignored warnings", C),
            _list("TreatSpecificWarningsAsErrors", "Warnings that are errors", C),
            _choice(
                "ExternalWarningLevel",
                "Warnings of external headers",
                C,
                "InheritWarningLevel=As above|TurnOffAllWarnings=Off|Level1=Level 1"
                "|Level2=Level 2|Level3=Level 3|Level4=Level 4",
            ),
            _switch("TreatAngleIncludeAsExternal", "<header> is external", C),
            _switch("MultiProcessorCompilation", "Several files at once", C, "false"),
            _switch("SDLCheck", "SDL checks", C),
            _choice(
                "PrecompiledHeader",
                "Precompiled header",
                C,
                "NotUsing=Off|Use|Create",
                "NotUsing",
            ),
            _text("PrecompiledHeaderFile", "Precompiled header file", C),
            _text("PrecompiledHeaderOutputFile", "Precompiled header output", C),
            _choice(
                "DebugInformationFormat",
                "Debug information",
                C,
                "None=Off|OldStyle=In the object files|ProgramDatabase=Program database"
                "|EditAndContinue=Edit and continue",
            ),
            _switch("SupportJustMyCode", "Just my code", C),
            _choice("DiagnosticsFormat", "Message format", C, "Classic|Column|Caret"),
            _switch("RunCodeAnalysis", "Code analysis", ""),
            _text("CodeAnalysisRuleSet", "Analysis rules", ""),
            _text("AdditionalOptions", "More options", C),
        ),
    ),
    (
        "Optimization",
        "gauge",
        (
            _choice(
                "Optimization",
                "Optimization",
                C,
                "Disabled=Off|MinSpace=Small code|MaxSpeed=Fast code|Full|Custom",
            ),
            _choice(
                "InlineFunctionExpansion",
                "Inline",
                C,
                "Default|Disabled=Off|OnlyExplicitInline=Only inline|AnySuitable=Any suitable",
            ),
            _choice("FavorSizeOrSpeed", "Prefer", C, "Neither|Size=Small code|Speed=Fast code"),
            _switch("IntrinsicFunctions", "Intrinsic functions", C),
            _switch("OmitFramePointers", "Omit frame pointers", C),
            _switch("EnableFiberSafeOptimizations", "Fiber-safe", C),
            _switch("WholeProgramOptimization", "Across files (/GL)", C),
            _switch("EnableUnitySupport", "Unity build", ""),
        ),
    ),
    (
        "Code generation",
        "braces",
        (
            _choice(
                "RuntimeLibrary",
                "Runtime",
                C,
                "MultiThreaded=Static (/MT)|MultiThreadedDLL=DLL (/MD)"
                "|MultiThreadedDebug=Static debug (/MTd)"
                "|MultiThreadedDebugDLL=DLL debug (/MDd)",
            ),
            _choice(
                "ExceptionHandling",
                "Exceptions",
                C,
                "Sync=C++ (/EHsc)|SyncCThrow=C++ and C (/EHs)|Async=With SEH (/EHa)|false=Off",
                "Sync",
            ),
            _choice(
                "BasicRuntimeChecks",
                "Runtime checks",
                C,
                "Default=Off|StackFrameRuntimeCheck=Stack frames"
                "|UninitializedLocalUsageCheck=Uninitialized variables"
                "|EnableFastChecks=Both",
            ),
            _switch("SmallerTypeCheck", "Check smaller types", C, "false"),
            _switch("BufferSecurityCheck", "Buffer checks", C, "true"),
            _choice("ControlFlowGuard", "Control flow guard", C, "Guard=On|false=Off"),
            _switch("GuardEHContMetadata", "Exception targets guard", C),
            _choice(
                "SpectreMitigation",
                "Spectre mitigation",
                K,
                "false=Off|Spectre=On|SpectreLoad=All loads|SpectreLoadCF=All control flow loads",
                "false",
            ),
            _switch("EnableASAN", "Address sanitizer", K, "false"),
            _switch("EnableFuzzer", "Fuzzer", K, "false"),
            _switch("FunctionLevelLinking", "Function level linking", C),
            _switch("StringPooling", "String pooling", C),
            _switch("MinimalRebuild", "Minimal rebuild", C),
            _switch("EnableParallelCodeGeneration", "Parallel code", C),
            _choice(
                "EnableEnhancedInstructionSet",
                "Instructions",
                C,
                "NotSet=Default|StreamingSIMDExtensions=SSE"
                "|StreamingSIMDExtensions2=SSE2|AdvancedVectorExtensions=AVX"
                "|AdvancedVectorExtensions2=AVX2|AdvancedVectorExtensions512=AVX-512"
                "|NoExtensions=None",
            ),
            _choice("FloatingPointModel", "Floating point", C, "Precise|Strict|Fast", "Precise"),
            _switch("FloatingPointExceptions", "Floating point exceptions", C, "false"),
            _choice(
                "StructMemberAlignment",
                "Struct alignment",
                C,
                "Default|1Byte=1 byte|2Bytes=2 bytes|4Bytes=4 bytes|8Bytes=8 bytes"
                "|16Bytes=16 bytes",
                "Default",
            ),
            _choice(
                "CallingConvention",
                "Calling convention",
                C,
                "Cdecl=__cdecl|FastCall=__fastcall|StdCall=__stdcall|VectorCall=__vectorcall",
                "Cdecl",
            ),
            _switch("CreateHotpatchableImage", "Hot patching", C),
        ),
    ),
    (
        "Language",
        "text",
        (
            _switch("ConformanceMode", "Strict standard", C),
            _switch("DisableLanguageExtensions", "No Microsoft extensions", C, "false"),
            _switch("RuntimeTypeInfo", "Type information", C, "true"),
            _switch("OpenMPSupport", "OpenMP", C),
            _switch("TreatWChar_tAsBuiltInType", "wchar_t is built in", C, "true"),
            _switch("ForceConformanceInForLoopScope", "Strict for loops", C, "true"),
            _switch("RemoveUnreferencedCodeData", "Drop unused code", C),
            _switch("EnforceTypeConversionRules", "Strict conversions", C),
            _switch("UseStandardPreprocessor", "Standard preprocessor", C),
            _switch("EnableModules", "Experimental modules", C),
            _switch("BuildStlModules", "Standard library modules", C),
            _switch("ScanSourceForModuleDependencies", "Scan for modules", C),
            _choice(
                "CompileAs",
                "Compile as",
                C,
                "Default|CompileAsC=C|CompileAsCpp=C++|CompileAsCppModule=C++ module"
                "|CompileAsHeaderUnit=Header unit",
            ),
        ),
    ),
    (
        "Compiler output",
        "file-code",
        (
            _text("ObjectFileName", "Object files", C),
            _text("ProgramDataBaseFileName", "Program database", C),
            _choice(
                "AssemblerOutput",
                "Assembler listing",
                C,
                "NoListing=Off|AssemblyCode=Assembler"
                "|AssemblyAndMachineCode=With machine code"
                "|AssemblyAndSourceCode=With source|All",
            ),
            _text("AssemblerListingLocation", "Listing folder", C),
            _switch("PreprocessToFile", "Only preprocess", C),
            _switch("PreprocessKeepComments", "Keep comments", C),
            _switch("GenerateXMLDocumentationFiles", "XML documentation", C),
            _switch("BrowseInformation", "Browse information", C),
            _switch("ShowIncludes", "List includes", C),
            _switch("UseFullPaths", "Full paths", C),
            _switch("SuppressStartupBanner", "No banner", C),
            _switch("OmitDefaultLibName", "Omit default library", C),
            _switch("IgnoreStandardIncludePath", "Ignore standard includes", C),
        ),
    ),
    (
        "Linker",
        "link",
        (
            _list("AdditionalDependencies", "Libraries", L),
            _list("AdditionalLibraryDirectories", "Library folders", L),
            _switch("IgnoreAllDefaultLibraries", "Ignore default libraries", L, "false"),
            _list("IgnoreSpecificDefaultLibraries", "Ignored libraries", L),
            _list("DelayLoadDLLs", "Delay loaded DLLs", L),
            _list("ForceSymbolReferences", "Forced symbols", L),
            _text("ModuleDefinitionFile", "Definition file", L),
            _text("OutputFile", "Output file", L),
            _text("ImportLibrary", "Import library", L),
            _choice(
                "SubSystem",
                "Subsystem",
                L,
                "Console|Windows|Native|NotSet=Not set|EFI Application"
                "|EFI Boot Service Driver|EFI ROM|EFI Runtime|POSIX",
            ),
            _text("MinimumRequiredVersion", "Subsystem version", L),
            _text("Version", "Version", L),
            _choice(
                "GenerateDebugInformation",
                "Debug information",
                L,
                "false=Off|true=On|DebugFastLink=Fast link|DebugFull=Full",
            ),
            _text("ProgramDatabaseFile", "Program database", L),
            _text("StripPrivateSymbols", "Public program database", L),
            _switch("GenerateMapFile", "Map file", L, "false"),
            _text("MapFileName", "Map file name", L),
            _switch("MapExports", "Exports in the map file", L, "false"),
            _switch("LinkIncremental", "Incremental linking", ""),
            _switch("TreatLinkerWarningAsErrors", "Warnings are errors", L, "false"),
            _choice(
                "ShowProgress",
                "Progress",
                L,
                "NotSet=Off|LinkVerbose=All|LinkVerboseLib=Libraries"
                "|LinkVerboseICF=Merged functions|LinkVerboseREF=Unused code",
            ),
            _choice(
                "ForceFileOutput",
                "Force output",
                L,
                "Enabled=Always|MultiplyDefinedSymbolOnly=Multiply defined"
                "|UndefinedSymbolOnly=Undefined",
            ),
            _switch("SuppressStartupBanner", "No banner", L),
            _text("AdditionalOptions", "More options", L),
        ),
    ),
    (
        "Linker advanced",
        "layers",
        (
            _switch("OptimizeReferences", "Drop unused code", L),
            _switch("EnableCOMDATFolding", "Merge equal functions", L),
            _choice(
                "LinkTimeCodeGeneration",
                "Link time optimization",
                L,
                "Default=Off|UseLinkTimeCodeGeneration=On"
                "|UseFastLinkTimeCodeGeneration=On, incremental"
                "|PGInstrument=Profile, instrument|PGOptimization=Profile, optimize"
                "|PGUpdate=Profile, update",
            ),
            _text("FunctionOrder", "Function order", L),
            _text("EntryPointSymbol", "Entry point", L),
            _switch("NoEntryPoint", "No entry point", L, "false"),
            _text("BaseAddress", "Base address", L),
            _switch("RandomizedBaseAddress", "Random base address", L, "true"),
            _switch("FixedBaseAddress", "Fixed base address", L, "false"),
            _switch("DataExecutionPrevention", "Data execution prevention", L, "true"),
            _switch("CETCompat", "Shadow stack", L),
            _switch("ImageHasSafeExceptionHandlers", "Safe exception handlers", L),
            _switch("LargeAddressAware", "Large addresses", L),
            _switch("TerminalServerAware", "Terminal server", L),
            _switch("SwapRunFromCD", "Copy from CD", L, "false"),
            _switch("SwapRunFromNET", "Copy from network", L, "false"),
            _choice("TargetMachine", "Target", L, _MACHINES),
            _switch("SetChecksum", "Checksum", L, "false"),
            _text("MergeSections", "Merge sections", L),
            _text("SpecifySectionAttributes", "Section attributes", L),
            _text("StackReserveSize", "Stack size", L),
            _text("StackCommitSize", "Stack commit", L),
            _text("HeapReserveSize", "Heap size", L),
            _text("HeapCommitSize", "Heap commit", L),
            _choice(
                "CreateHotPatchableImage",
                "Hot patching",
                L,
                "Enabled=On|X86Image=x86|X64Image=x64",
            ),
            _choice("Driver", "Driver", L, "NotSet=Off|Driver=On|UpOnly=One processor|WDM"),
            _switch("SupportUnloadOfDelayLoadedDLL", "Unload delay loaded DLLs", L),
            _switch("SupportNobindOfDelayLoadedDLL", "No bind of delay loaded DLLs", L),
            _switch("IgnoreImportLibrary", "Ignore import library", "", "false"),
            _switch("Profile", "Profiling", L, "false"),
        ),
    ),
    (
        "Manifest",
        "shield-check",
        (
            _switch("GenerateManifest", "Manifest", "", "true"),
            _switch("EmbedManifest", "Embed", "", "true"),
            _switch("EnableUAC", "UAC", L, "true"),
            _choice(
                "UACExecutionLevel",
                "Rights",
                L,
                "AsInvoker=As the caller|HighestAvailable=Highest available"
                "|RequireAdministrator=Administrator",
                "AsInvoker",
            ),
            _switch("UACUIAccess", "Access to other windows", L, "false"),
            _switch("AllowIsolation", "Isolation", L, "true"),
            _text("ManifestFile", "File", L),
            _list("AdditionalManifestDependencies", "Dependencies", L),
            _list("AdditionalManifestFiles", "More manifests", "Manifest"),
            _choice(
                "EnableDpiAwareness",
                "High DPI",
                "Manifest",
                "false=Off|true=System|PerMonitorHighDPIAware=Per monitor",
            ),
            _text("AdditionalOptions", "More options", "Manifest"),
        ),
    ),
    (
        "Static library",
        "archive",
        (
            _text("OutputFile", "Output file", "Lib"),
            _list("AdditionalDependencies", "Libraries", "Lib"),
            _list("AdditionalLibraryDirectories", "Library folders", "Lib"),
            _choice("TargetMachine", "Target", "Lib", _MACHINES),
            _choice("SubSystem", "Subsystem", "Lib", "Console|Windows|Native|NotSet=Not set"),
            _text("ModuleDefinitionFile", "Definition file", "Lib"),
            _switch("IgnoreAllDefaultLibraries", "Ignore default libraries", "Lib"),
            _list("IgnoreSpecificDefaultLibraries", "Ignored libraries", "Lib"),
            _list("ExportNamedFunctions", "Exports", "Lib"),
            _list("ForceSymbolReferences", "Forced symbols", "Lib"),
            _switch("LinkTimeCodeGeneration", "Link time optimization", "Lib"),
            _switch("TreatLibWarningAsErrors", "Warnings are errors", "Lib", "false"),
            _switch("SuppressStartupBanner", "No banner", "Lib"),
            _text("AdditionalOptions", "More options", "Lib"),
        ),
    ),
    (
        "Resources",
        "columns",
        (
            _list("PreprocessorDefinitions", "Defines", R),
            _list("UndefinePreprocessorDefinitions", "Undefines", R),
            _list("AdditionalIncludeDirectories", "Include folders", R),
            _text("Culture", "Language", R),
            _text("ResourceOutputFileName", "Output file", R),
            _switch("NullTerminateStrings", "Terminate strings", R, "false"),
            _switch("IgnoreStandardIncludePath", "Ignore standard includes", R, "false"),
            _switch("ShowProgress", "Progress", R),
            _switch("SuppressStartupBanner", "No banner", R),
            _text("AdditionalOptions", "More options", R),
        ),
    ),
    (
        "Events",
        "bolt",
        (
            _lines("Command", "Before build", "PreBuildEvent"),
            _text("Message", "Before build, message", "PreBuildEvent"),
            _switch("PreBuildEventUseInBuild", "Before build, on", "", "true"),
            _lines("Command", "Before link", "PreLinkEvent"),
            _text("Message", "Before link, message", "PreLinkEvent"),
            _switch("PreLinkEventUseInBuild", "Before link, on", "", "true"),
            _lines("Command", "After build", "PostBuildEvent"),
            _text("Message", "After build, message", "PostBuildEvent"),
            _switch("PostBuildEventUseInBuild", "After build, on", "", "true"),
            _lines("Command", "Custom step", "CustomBuildStep"),
            _text("Message", "Custom step, message", "CustomBuildStep"),
            _list("Outputs", "Custom step, outputs", "CustomBuildStep"),
            _list("Inputs", "Custom step, inputs", "CustomBuildStep"),
        ),
    ),
)
SETTINGS = {setting.key: setting for _, _, group in CATALOG for setting in group}


# of projects for .NET. All of them are plain properties
_FRAMEWORKS = (
    "net10.0=.NET 10|net9.0=.NET 9|net8.0=.NET 8|net10.0-windows=.NET 10 for Windows"
    "|net9.0-windows=.NET 9 for Windows|net8.0-windows=.NET 8 for Windows"
    "|netstandard2.1=.NET Standard 2.1|netstandard2.0=.NET Standard 2.0"
    "|net481=.NET Framework 4.8.1|net48=.NET Framework 4.8|net472=.NET Framework 4.7.2"
)
_RUNTIMES = (
    "win-x64=Windows x64|win-x86=Windows x86|win-arm64=Windows ARM64|linux-x64=Linux x64"
    "|linux-arm64=Linux ARM64|osx-arm64=macOS ARM64|osx-x64=macOS x64"
)
SHARP: tuple[tuple[str, str, tuple[Setting, ...]], ...] = (
    (
        "General",
        "sliders",
        (
            _choice("TargetFramework", "Framework", "", _FRAMEWORKS),
            _text("TargetFrameworks", "Several frameworks", ""),
            _choice(
                "OutputType",
                "Output",
                "",
                "Exe=Program with console|WinExe=Program with window|Library",
                "Library",
            ),
            _text("AssemblyName", "Output name", ""),
            _text("RootNamespace", "Namespace", ""),
            _text("StartupObject", "Start class", ""),
            _text("ApplicationIcon", "Icon", ""),
            _text("ApplicationManifest", "Manifest", ""),
            _switch("UseWPF", "WPF", "", "false"),
            _switch("UseWindowsForms", "Windows Forms", "", "false"),
            _choice(
                "ApplicationHighDpiMode",
                "High DPI",
                "",
                "DpiUnaware=Off|SystemAware=System|PerMonitor=Per monitor"
                "|PerMonitorV2=Per monitor, version 2",
            ),
            _switch("InvariantGlobalization", "Without languages", "", "false"),
        ),
    ),
    (
        "Compiler",
        "code",
        (
            _choice(
                "LangVersion",
                "C# version",
                "",
                "latest=Latest|preview=Preview|14.0=C# 14|13.0=C# 13|12.0=C# 12|11.0=C# 11"
                "|10.0=C# 10|9.0=C# 9|8.0=C# 8|7.3=C# 7.3",
            ),
            _choice(
                "Nullable",
                "Nullable types",
                "",
                "enable=On|warnings=Warnings only|annotations=Annotations only|disable=Off",
                "disable",
            ),
            _choice("ImplicitUsings", "Usual usings", "", "enable=On|disable=Off", "disable"),
            _switch("AllowUnsafeBlocks", "Unsafe code", "", "false"),
            _switch("CheckForOverflowUnderflow", "Check for overflow", "", "false"),
            _list("DefineConstants", "Defines", ""),
            _switch("Optimize", "Optimize", ""),
            _switch("Deterministic", "Same output for same code", "", "true"),
            _choice("FileAlignment", "File alignment", "", "512|1024|2048|4096|8192"),
        ),
    ),
    (
        "Warnings",
        "alert",
        (
            _choice(
                "WarningLevel",
                "Warning level",
                "",
                "0=Off|1|2|3|4|5|6|7|8|9|9999=Everything",
            ),
            _switch("TreatWarningsAsErrors", "Warnings are errors", "", "false"),
            _list("WarningsAsErrors", "Errors instead of warnings", ""),
            _list("WarningsNotAsErrors", "Always warnings", ""),
            _list("NoWarn", "Ignored warnings", ""),
            _switch("EnableNETAnalyzers", "Analyzers", "", "true"),
            _choice(
                "AnalysisLevel",
                "Analysis version",
                "",
                "latest=Latest|preview=Preview|10.0=.NET 10|9.0=.NET 9|8.0=.NET 8",
                "latest",
            ),
            _choice(
                "AnalysisMode",
                "Analysis",
                "",
                "None=Off|Default|Minimum|Recommended|All=Everything",
                "Default",
            ),
            _switch("EnforceCodeStyleInBuild", "Code style in build", "", "false"),
            _switch("CodeAnalysisTreatWarningsAsErrors", "Analysis warnings are errors", ""),
        ),
    ),
    (
        "Output",
        "archive",
        (
            _choice(
                "PlatformTarget",
                "Platform",
                "",
                "AnyCPU=Any CPU|x64|x86|ARM64",
                "AnyCPU",
            ),
            _switch("Prefer32Bit", "Prefer 32-bit", "", "false"),
            _text("OutputPath", "Output folder", ""),
            _text("BaseOutputPath", "Base of the output", ""),
            _text("IntermediateOutputPath", "Temporary folder", ""),
            _switch("AppendTargetFrameworkToOutputPath", "Framework in the folder", "", "true"),
            _choice(
                "DebugType",
                "Debug information",
                "",
                "portable=Portable file|embedded=Inside the program|full=Windows file|none=Off",
                "portable",
            ),
            _switch("DebugSymbols", "Debug symbols", ""),
            _switch("GenerateDocumentationFile", "Documentation file", "", "false"),
            _switch("CopyLocalLockFileAssemblies", "Copy packages", ""),
            _switch("ProduceReferenceAssembly", "Reference assembly", ""),
        ),
    ),
    (
        "Runtime",
        "gauge",
        (
            _switch("ServerGarbageCollection", "Server garbage collection", "", "false"),
            _switch("ConcurrentGarbageCollection", "Concurrent garbage collection", "", "true"),
            _switch("TieredCompilation", "Tiered compilation", "", "true"),
            _switch("TieredPGO", "Optimize while running", "", "true"),
            _choice(
                "RollForward",
                "Newer runtimes",
                "",
                "Minor|Major|LatestPatch=Latest patch|LatestMinor=Latest minor"
                "|LatestMajor=Latest major|Disable=Never",
                "Minor",
            ),
            _text("RuntimeFrameworkVersion", "Runtime version", ""),
        ),
    ),
    (
        "Publish",
        "upload",
        (
            _choice("RuntimeIdentifier", "For", "", _RUNTIMES),
            _list("RuntimeIdentifiers", "For several", ""),
            _switch("SelfContained", "With the runtime", "", "false"),
            _switch("PublishSingleFile", "Single file", "", "false"),
            _switch("IncludeNativeLibrariesForSelfExtract", "Native libraries inside", ""),
            _switch("EnableCompressionInSingleFile", "Compress", ""),
            _switch("PublishReadyToRun", "Compile ahead", "", "false"),
            _switch("PublishTrimmed", "Leave out unused code", "", "false"),
            _choice("TrimMode", "Trimming", "", "full=Everything|partial=Only marked parts"),
            _switch("PublishAot", "Native program", "", "false"),
        ),
    ),
    (
        "Package",
        "tag",
        (
            _text("Version", "Version", ""),
            _text("AssemblyVersion", "Assembly version", ""),
            _text("FileVersion", "File version", ""),
            _text("InformationalVersion", "Version as text", ""),
            _text("Product", "Product", ""),
            _text("Company", "Company", ""),
            _text("Copyright", "Copyright", ""),
            _text("Authors", "Authors", ""),
            _text("Description", "Description", ""),
            _switch("IsPackable", "Make a package", ""),
            _switch("GeneratePackageOnBuild", "Package with every build", "", "false"),
            _text("PackageId", "Package name", ""),
            _text("PackageTags", "Tags", ""),
            _text("PackageProjectUrl", "Website", ""),
            _text("RepositoryUrl", "Repository", ""),
            _text("PackageLicenseExpression", "License", ""),
            _text("PackageReadmeFile", "Readme", ""),
        ),
    ),
    (
        "Events",
        "bolt",
        (
            _lines("PreBuildEvent", "Before build", ""),
            _lines("PostBuildEvent", "After build", ""),
            _choice(
                "RunPostBuildEvent",
                "After build, when",
                "",
                "Always=Always|OnBuildSuccess=Without errors|OnOutputUpdated=With a new output",
                "OnBuildSuccess",
            ),
        ),
    ),
    (
        "Tests",
        "test",
        (
            _switch("IsTestProject", "Has tests", ""),
            _switch("IsPublishable", "Can be published", ""),
            _switch("CollectCoverage", "Coverage", ""),
            _switch("EnableMSTestRunner", "Runner of MSTest", ""),
            _switch("UseMicrosoftTestingPlatformRunner", "Newer runner", ""),
        ),
    ),
)
SHARP_SETTINGS = {setting.key: setting for _, _, group in SHARP for setting in group}


def split_list(setting: Setting, text: str) -> tuple[list[str], bool]:
    """The entries of a list, and whether it adds the inherited ones."""
    parts = [part.strip() for part in text.split(";")]
    return [p for p in parts if p and p != setting.inherited], setting.inherited in parts


def join_list(setting: Setting, entries: list[str], inherit: bool) -> str:
    parts = [entry.strip() for entry in entries if entry.strip()]
    return ";".join([*parts, setting.inherited] if inherit else parts)
