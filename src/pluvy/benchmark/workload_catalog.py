"""Registered workload families selectable by name from the performance CLI."""

from pluvy.benchmark.git_workload import GitChangeWorkload
from pluvy.benchmark.synthetic_workloads import (
    GoMultiFileWorkload,
    JavaOverloadWorkload,
    RustMacrosWorkload,
    SingleFileWorkload,
    TsxMultiFileWorkload,
    TsxSingleFileWorkload,
    TypedSingleFileWorkload,
    TypeScriptMultiFileWorkload,
)
from pluvy.benchmark.workloads import RepositoryWorkload, WorkloadGenerator

WORKLOAD_GENERATORS: dict[str, WorkloadGenerator] = {
    "repository": RepositoryWorkload(),
    "go-multi": GoMultiFileWorkload(),
    "ts-multi": TypeScriptMultiFileWorkload(),
    "tsx-multi": TsxMultiFileWorkload(),
    "js-single": SingleFileWorkload(),
    "ts-single": TypedSingleFileWorkload(),
    "tsx-single": TsxSingleFileWorkload(),
    "java-overloads": JavaOverloadWorkload(),
    "rust-macros": RustMacrosWorkload(),
    "git-change": GitChangeWorkload(),
}
