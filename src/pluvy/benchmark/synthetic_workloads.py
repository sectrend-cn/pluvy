"""Deterministic synthetic source workloads for language performance scenarios."""

from pluvy.benchmark.workloads import SyntheticWorkload, WorkloadFile


class GoMultiFileWorkload(SyntheticWorkload):
    """Cross-package Go files with struct fields, generics and encoding calls."""

    identifier = "go-multi"
    default_sizes = (50, 200, 500)
    scale_unit = "files"
    third_party_modules = ("encoding/json", "fmt", "testing")
    _GROUPS = 8

    def artifacts(self, size: int) -> tuple[WorkloadFile, ...]:
        files: list[WorkloadFile] = []
        for index in range(size):
            group = index % self._GROUPS
            next_index = (index + 1) % size
            files.append(
                WorkloadFile(
                    f"src/g{group}/mod_{index}.go",
                    self._module(index, next_index),
                )
            )
        return tuple(files)

    def _module(self, index: int, next_index: int) -> str:
        group = index % self._GROUPS
        next_group = next_index % self._GROUPS
        lines = [
            f"package g{group}",
            "",
            "import (",
            '    "encoding/json"',
            '    "fmt"',
            f'    nextpkg "example.com/perf/g{next_group}"',
            ")",
            "",
            f"type Record_{index} struct {{",
            "    FieldA int",
            "    FieldB string",
            "}",
            "",
            f"func Build_{index}(value int) int {{",
            '    data, err := json.Marshal(map[string]int{"value": value})',
            "    if err != nil {",
            "        return value",
            "    }",
            '    _ = fmt.Sprintf("%d", len(data))',
            f"    nested := nextpkg.Build_{next_index}(value)",
            "    return value + len(data) + nested",
            "}",
            "",
            f"func (record *Record_{index}) MethodA(value int) int {{",
            "    record.FieldA = value",
            f"    return Build_{index}(value) + record.FieldA",
            "}",
            "",
            f"type Box_{index}[T comparable] struct {{",
            "    Value T",
            "}",
            "",
            f"func Encode_{index}(value int) string {{",
            "    data, err := json.Marshal(value)",
            "    if err != nil {",
            '        return ""',
            "    }",
            "    return string(data)",
            "}",
        ]
        return "\n".join(lines) + "\n"


class TypeScriptMultiFileWorkload(SyntheticWorkload):
    """Multi-file TypeScript classes with constructor parameter properties and inheritance."""

    identifier = "ts-multi"
    default_sizes = (50, 200, 500)
    scale_unit = "files"
    third_party_modules = ("JSON", "node:fs", "fs")
    extension = "ts"
    _GROUPS = 8

    def artifacts(self, size: int) -> tuple[WorkloadFile, ...]:
        files: list[WorkloadFile] = []
        for index in range(size):
            group = index % self._GROUPS
            next_index = (index + 1) % size
            files.append(
                WorkloadFile(
                    f"src/g{group}/mod_{index}.{self.extension}",
                    self._module(index, next_index),
                )
            )
        return tuple(files)

    def _module(self, index: int, next_index: int) -> str:
        next_group = next_index % self._GROUPS
        imported = f"../g{next_group}/mod_{next_index}.{self.extension}"
        lines = [
            f'import {{ item_{next_index} }} from "{imported}";',
            "",
            f"export interface Payload_{index} {{",
            "  value: number | null;",
            "  name?: string;",
            "}",
            "",
            f"export class Base_{index} {{",
            "  readonly label: string;",
            "  constructor(private id: number, protected title: string) {",
            "    this.label = title;",
            "  }",
            "  describe(): string {",
            "    return `${this.id}:${this.title}:${this.label}`;",
            "  }",
            "}",
            "",
            f"export class Model_{index} extends Base_{index} {{",
            "  constructor(private x: number, private y: number, title: string) {",
            "    super(x, title);",
            "  }",
            "  sum(): number {",
            "    return this.x + this.y;",
            "  }",
            "  encode(value: number): string {",
            "    return JSON.stringify(JSON.parse(JSON.stringify(value)));",
            "  }",
            "}",
            "",
            f"export function item_{index}(value: number): number {{",
            f'  const model = new Model_{index}(value, value + 1, "m{index}");',
            f"  return model.sum() + item_{next_index}(value);",
            "}",
            *self._component_lines(index),
        ]
        return "\n".join(lines) + "\n"

    def _component_lines(self, index: int) -> tuple[str, ...]:
        return (f"export const moduleMarker_{index} = {index};",)


class TsxMultiFileWorkload(TypeScriptMultiFileWorkload):
    """Multi-file TSX sources that exercise parameter properties and JSX parsing."""

    identifier = "tsx-multi"
    extension = "tsx"

    def _component_lines(self, index: int) -> tuple[str, ...]:
        return (
            f"export function View_{index}(): JSX.Element {{",
            f'  return <div className="perf">{{item_{index}(1)}}</div>;',
            "}",
        )


class SingleFileWorkload(SyntheticWorkload):
    """JavaScript-family single-file workloads with guarded projection declarations."""

    identifier = "js-single"
    default_sizes = (500, 1500, 3000)
    scale_unit = "lines"
    third_party_modules = ("JSON", "node:fs", "fs")
    file_name = "src/perf.js"

    def artifacts(self, size: int) -> tuple[WorkloadFile, ...]:
        return (WorkloadFile(self.file_name, self._source(size)),)

    def _measure_scale(self, files: tuple[WorkloadFile, ...]) -> int:
        return len(files[0].content.splitlines())

    def _source(self, size: int) -> str:
        lines = list(self._projection_lines(self._projection_fields(size)))
        tail = list(self._tail_lines())
        if len(lines) + len(tail) > size:
            tail = []
        index = 0
        while len(lines) + len(self._class_lines(index)) + len(tail) <= size:
            lines.extend(self._class_lines(index))
            index += 1
        while len(lines) + len(tail) < size:
            lines.append(self._declaration_line(index))
            index += 1
        lines.extend(tail)
        return "\n".join(lines) + "\n"

    def _projection_fields(self, size: int) -> int:
        return min(12, max(3, size // 100))

    def _projection_lines(self, fields: int) -> tuple[str, ...]:
        lines = ["function project(source, target) {"]
        for field in range(fields):
            lines.append(f"  if (source.f{field} !== undefined) target.f{field} = source.f{field};")
        lines.append("}")
        return tuple(lines)

    def _class_lines(self, index: int) -> tuple[str, ...]:
        return (
            f"class Item{index} {{",
            f"  value = {index};",
            "  method(input) { return input + this.value; }",
            "}",
        )

    def _declaration_line(self, index: int) -> str:
        return f"const item_{index} = {index};"

    def _tail_lines(self) -> tuple[str, ...]:
        return ()


class TypedSingleFileWorkload(SingleFileWorkload):
    """TypeScript single-file workloads with typed guarded projection declarations."""

    identifier = "ts-single"
    file_name = "src/perf.ts"

    def _projection_lines(self, fields: int) -> tuple[str, ...]:
        properties = "; ".join(f"f{field}?: number" for field in range(fields))
        lines = [
            f"function project(source: {{ {properties} }}, target: {{ {properties} }}): void {{"
        ]
        for field in range(fields):
            lines.append(f"  if (source.f{field} !== undefined) target.f{field} = source.f{field};")
        lines.append("}")
        return tuple(lines)

    def _class_lines(self, index: int) -> tuple[str, ...]:
        return (
            f"class Item{index} {{",
            f"  value: number = {index};",
            "  method(input: number): number { return input + this.value; }",
            "}",
        )

    def _declaration_line(self, index: int) -> str:
        return f"const item_{index}: number = {index};"


class TsxSingleFileWorkload(TypedSingleFileWorkload):
    """TSX single-file workload with guarded projection declarations and JSX."""

    identifier = "tsx-single"
    file_name = "src/perf.tsx"

    def _tail_lines(self) -> tuple[str, ...]:
        return (
            "function helper(value: number): number { return value + 1; }",
            "export function View() {",
            "  return <section>{helper(1)}</section>;",
            "}",
        )


class JavaOverloadWorkload(SyntheticWorkload):
    """Java overload families and repeated type identifiers."""

    identifier = "java-overloads"
    default_sizes = (100, 300)
    scale_unit = "lines"
    third_party_modules = ("java.util", "com.fasterxml.jackson", "org.junit")

    def artifacts(self, size: int) -> tuple[WorkloadFile, ...]:
        return (WorkloadFile("src/OverloadWorkload.java", self._source(size)),)

    def _measure_scale(self, files: tuple[WorkloadFile, ...]) -> int:
        return len(files[0].content.splitlines())

    def _source(self, size: int) -> str:
        lines = [
            "package workload;",
            "",
            "import java.util.List;",
            "import java.util.Map;",
            "",
            "public class OverloadWorkload {",
        ]
        index = 0
        while len(lines) + len(self._overload_chunk(index)) + 1 <= size:
            lines.extend(self._overload_chunk(index))
            index += 1
        while len(lines) + 1 < size:
            lines.append(f"    static class Extra{index} {{ int value = {index}; }}")
            index += 1
        lines.append("}")
        return "\n".join(lines) + "\n"

    def _overload_chunk(self, index: int) -> tuple[str, ...]:
        return (
            f"    static class Data{index} {{ int value = {index}; }}",
            "",
            f"    static int pick_{index}(int value) {{ return value + {index}; }}",
            f"    static long pick_{index}(long value) {{ return value + {index}L; }}",
            f"    static int pick_{index}(String value) {{ return value.length() + {index}; }}",
            f"    static int pick_{index}(Data{index} value) {{ return value.value; }}",
            "",
        )


class RustMacrosWorkload(SyntheticWorkload):
    """Rust macro definitions and invocations interleaved with let-binding functions."""

    identifier = "rust-macros"
    default_sizes = (100, 300)
    scale_unit = "lines"
    third_party_modules = ("serde_json", "std::fs")

    def artifacts(self, size: int) -> tuple[WorkloadFile, ...]:
        return (WorkloadFile("src/lib.rs", self._source(size)),)

    def _measure_scale(self, files: tuple[WorkloadFile, ...]) -> int:
        return len(files[0].content.splitlines())

    def _source(self, size: int) -> str:
        lines = [
            "macro_rules! define_value {",
            "    ($name:ident, $value:expr) => {",
            "        fn $name() -> i64 {",
            "            $value",
            "        }",
            "    };",
            "}",
            "",
        ]
        index = 0
        while len(lines) + len(self._binding_chunk(index)) <= size:
            lines.extend(self._binding_chunk(index))
            index += 1
        while len(lines) < size:
            lines.append(f"fn pad_{index}() -> i64 {{ let value = {index}; value }}")
            index += 1
        return "\n".join(lines) + "\n"

    def _binding_chunk(self, index: int) -> tuple[str, ...]:
        return (
            f"define_value!(macro_value_{index}, {index});",
            "",
            f"fn bindings_{index}(input: i64) -> i64 {{",
            f"    let first = input + {index};",
            "    let second = first * 2;",
            "    let mut total = second;",
            "    total += first;",
            "    total",
            "}",
        )
